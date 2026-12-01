# Performance

## Test data: 1 million rows

`uv run moringa-pipeline scale-data --factor 50` writes 50 copies of the source extracts to
`data/scaled/` (not in Git). Copy 0 is the real data; every other copy gets new IDs, new
emails and new phone numbers, so the copies are new people, not duplicates. Every dirty value
is copied as-is, so the whole pipeline runs at scale with the same mix of problems.

The scaled data was loaded through the normal pipeline into a separate database,
`warehouse_perf`, so the copies never mix with the real numbers:

```bash
docker compose exec postgres psql -U airflow -c "create database warehouse_perf owner warehouse"
WAREHOUSE_DB=warehouse_perf DATA_DIR=data/scaled uv run moringa-pipeline migrate
WAREHOUSE_DB=warehouse_perf DATA_DIR=data/scaled uv run moringa-pipeline run
```

| Table | Rows |
| --- | --- |
| `dw.fct_lead` (largest fact) | **1,000,000** |
| `dw.dim_person` | 944,622 |
| `dw.fct_payment` | 435,300 |
| `dw.fct_application` | 299,000 |

The scaled load behaved exactly like the real one: rejects were 50 times the real ones
(1,000 future-dated applications, 14,200 duplicate transactions), and the same 54 of 55
data-quality checks passed.

**Pipeline time at 1M rows: 11 min 52 s** on a laptop (WSL2, Docker): extract 42 s,
transform 201 s (leads 139 s), load about 7.5 min, checks about 20 s. That is fine for a
weekly batch. The load is the part to improve next (see the end).

Machine: WSL2 on a laptop, Postgres 16 in Docker with default settings, except `shm_size`
raised to 512 MB. Docker's 64 MB default made parallel queries fail at this size ("could not
resize shared memory segment … No space left on device").

## Query times at 1M rows

Median of three runs (`EXPLAIN ANALYZE` execution time), after tuning:

| Query | Time | Notes |
| --- | --- | --- |
| q1 funnel | 2.8 s | Was the slowest by far; tuned below |
| q2 marketing cost | 0.9 s | |
| q3 revenue | 1.8 s | |
| q4 time to convert | 3.7 s | Percentiles over 299,000 applicants |
| q5 duplicate leads | 15.2 s | Two sorts of 1M staging rows; see below |
| q1 from `mart.funnel` | **0.01 s** | What the dashboard runs |

## Tuning the slowest query: q1, the funnel

### Before

The funnel decides, for each application, whether it has been paid:

```sql
(exists (select 1 from dw.fct_payment p
         where p.application_id = a.application_id and p.payment_type = 'payment'))::int
```

`fct_payment.application_id` had no index, so the plan
([full plan](perf/q1_before_plan.txt)) runs this subquery once per application, and each run is a
sequential scan of every payment:

```
->  Hash Join  (cost=1.11..1731272723.60 rows=299000 ...)
      ->  Seq Scan on fct_application a  (rows=299000)
      SubPlan 1
        ->  Seq Scan on fct_payment p  (cost=0.00..17370.50 rows=3 width=0)
              Filter: ((application_id = a.application_id) AND (payment_type = 'payment'))
```

That is 299,000 scans × 435,300 rows, about 130 billion row visits. The planner's cost is
1.7 billion, against about 37,000 for reading every lead. **Measured: 6 h 8 min**
(22,078 s; [`EXPLAIN ANALYZE`](perf/q1_before.txt), run on a copy of the 1M-row database
taken before the index). The plan shows the subquery executed `loops=299000` times, each
removing about 325,000 payment rows, with 2.4 billion buffer reads in total. A first
estimate of 3–5 hours, from timing single subquery runs at 35–160 ms, was too low. On the
real data (6,000 applications) the same plan took about 1 s, which is how the problem hid
until the data grew: the cost grows with applications × payments, not with either one.

### After, step 1: a partial index

```sql
create index ix_fct_payment_application_paid
    on dw.fct_payment (application_id)
    where payment_type = 'payment';
```

Each per-application question becomes an index-only lookup, about 0.011 ms, with no table
reads ([full plan](perf/q1_after_index.txt)):

```
SubPlan 1
  ->  Index Only Scan using ix_fct_payment_application_paid on fct_payment p
        (actual time=0.011..0.011 rows=1 loops=299000)
        Index Cond: (application_id = a.application_id)
        Heap Fetches: 0
```

**6.7 s.** The remaining time is 3.6 s for the 299,000 lookups, 1.3 s of JIT compilation,
and about 1.6 s for scanning leads and aggregating.

### After, step 2: ask once, not 299,000 times

The subquery is replaced by one set of paid applications, joined once:

```sql
paid_applications as (
    select distinct application_id from dw.fct_payment
    where payment_type = 'payment' and application_id is not null
)
... left join paid_applications p using (application_id)
```

Postgres builds the set with one index-only scan of the new index, then hash-joins it
([full plan](perf/q1_after_rewrite.txt)). **2.3–2.8 s**, with identical results (compared row
by row). This is now the shipped q1. Turning JIT off was also tried; it made the rewritten
query slower (2.8 s against 2.3 s), so JIT stays on.

### After, step 3: a materialised view for the dashboard

`mart.funnel` stores the funnel already counted by intake × program × channel × date:
11,156 rows (1.5 MB) in place of 1.2M lead and application rows. The same funnel from the
mart ([query](perf/q1_from_mart.sql), [plan](perf/q1_after_mart.txt)) runs in **10 ms**,
and a test checks that it returns exactly what q1 returns.

| q1 at 1M rows | Time |
| --- | --- |
| Before | 22,078 s (6 h 8 min) |
| + partial index | 6.7 s |
| + query rewrite (shipped q1) | 2.3–2.8 s |
| From `mart.funnel` (dashboard) | 0.01 s |

### Why these choices, and the trade-offs

- **Index.** It turns a per-row scan into a lookup, and lets the rewritten query read 7.8 MB
  of index instead of the 85 MB table (9% extra storage). Being partial, it skips refunds,
  which are never looked up. The write cost is one index entry per payment, a few seconds
  on a weekly load. It also halves the `enrolled_without_payment` check (337 ms to 176 ms).
- **Materialised views** (`mart.funnel`, `mart.lead_cohorts`, `mart.spend_monthly`,
  `mart.revenue`, `mart.collections_daily`, and `mart.journey` for time to convert). These
  are what keep each dashboard view under 2 s at 1M rows: measured with an empty cache, the
  funnel page takes 1.0 s, marketing 0.4 s and revenue 0.1 s; cached, 0.1–0.2 s.
  - Storage is under 3 MB for the first five. `mart.journey` keeps one row per applicant
    (299,000 rows, 26 MB with its index), because medians and percentiles cannot be pre-summed and
    still be filtered by intake and program.
  - Refresh strategy: they are refreshed at the end of every load, inside the load's
    transaction (about 10 s at 1M rows). The dashboard never sees marts that disagree with
    the facts, and `CONCURRENTLY` lets it keep reading the previous version during a refresh.
  - Staleness: the marts are exactly as fresh as the warehouse, which changes only when the
    weekly load runs. Every dashboard page shows that load's time.
  - The cost: logic now exists twice, in the query and in the view. A test compares them so
    they cannot drift apart.
- **Partitioning: not chosen yet.** At 1M rows the whole of `fct_lead` is about 150 MB and
  fits in memory, so partitions would add DDL and planning overhead without saving any
  reads. If facts grew to tens of millions, range-partitioning `fct_lead` and `fct_payment`
  by month would make loads and old-data deletion cheaper (detach a partition instead of a
  big `DELETE`). The trade-off is that every query must filter on the partition key to
  benefit, and the natural-key unique constraints would have to include that key.

## Other findings at scale

- **q5 (15 s)** ranks duplicates over the 1M staging rows, sorting twice: once for the
  current-version view and once for the window. It is an operational query, not on the
  dashboard, and the warehouse already stores its answer as `fct_lead.is_primary`. If it
  were needed often, it would read `dw.fct_lead` joined to `dim_person` instead.
- **The load (about 7.5 min)** is dominated by `fct_application` (about 2.5 min). For each
  application it checks for a lead in `staging.current_leads`, a `DISTINCT ON` view over 1M
  rows. Materialising the current versions once per load, as temporary tables with indexes,
  would remove the repeated sorts. Next on the list if loads need to be faster.
- **Transform (leads 139 s for 1M)** is row-by-row Python for the normalisers. It is fine
  weekly; vectorising the email and phone rules with pandas string methods would roughly
  halve it.
