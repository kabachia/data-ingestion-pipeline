# data-ingestion-pipeline

Moringa admissions funnel and revenue pipeline: messy source CSVs → raw and staging
layers → a star-schema warehouse in Postgres → a Dash dashboard served from Flask,
orchestrated by Airflow.

> Work in progress. Sections for architecture, decisions and known limitations are added
> in the last step.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/moringa_pipeline/` | The pipeline package: config, logging, runs, extract, transform, CLI |
| `src/moringa_bi/` | The Flask + Dash dashboard: data-access layer, pages, charts, sign-in |
| `src/moringa_pipeline/transform/` | Cleaning rules: value normalisers, mappings, FX, one function per source |
| `src/moringa_pipeline/sql/migrations/` | Warehouse DDL as numbered migrations |
| `src/moringa_pipeline/sql/load/` | Warehouse load: one upsert per dimension and fact, then the mart refresh |
| `conf/pipeline.yaml` | Source file patterns, keys and expected columns; business settings |
| `conf/mappings.yaml` | Program, channel and campaign aliases used by the cleaning rules |
| `conf/fx_rates.csv` | Exchange rates to KES |
| `conf/dashboard_users.yaml` | Dashboard accounts, roles and SSO group mapping (no passwords) |
| `candidate_data/` | Source extracts and reference tables provided for the assessment |
| `tests/` | pytest suite; `tests/fixtures/small/` is a hand-made dataset with known answers |
| `airflow/dags/` | The Airflow DAG (`moringa_pipeline.py`) |
| `docker/` | Postgres init script; the app image (pipeline CLI + dashboard); the Airflow image |
| `docker-compose.yml` | The whole stack: Postgres, first load, dashboard, Airflow |
| `scripts/smoke_test.sh` | Checks a running stack: sign-in, data present, roles enforced |
| `.github/workflows/` | CI on every push; release on a version tag |

## Quick start

Requires Docker. One command starts everything, from an empty database to a dashboard with
the candidate data loaded:

```bash
cp .env.example .env                  # demo settings; on Linux/WSL set AIRFLOW_UID=$(id -u)
docker compose up -d --build --wait   # returns once every service is healthy (first build: minutes)
scripts/smoke_test.sh                 # optional: checks sign-in, data and roles
```

| What | Where |
| --- | --- |
| Dashboard | http://localhost:8050 (`finance` / `finance-demo`; other accounts under [Dashboard](#dashboard)) |
| Airflow | http://localhost:8080 (`airflow` / `airflow`; the DAG starts paused) |
| Warehouse | `postgresql://warehouse:warehouse@localhost:5432/warehouse` |

Start-up order is handled by Compose: `postgres` → `pipeline-init` (creates or upgrades the
schema, then runs the pipeline over `candidate_data/`; both idempotent) → `dashboard`, and
`postgres` → `airflow-init` → the Airflow services, which run later loads on schedule.
`pipeline-init` runs on every `up` and loads only files it has not seen. If its run fails
(for example a critical data-quality check), the failure is recorded and alerted, and the
dashboard still starts and shows that status.

## Development setup

For working on the code outside containers. Requires [uv](https://docs.astral.sh/uv/) and Docker.

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env                  # then set AIRFLOW_UID=$(id -u), FERNET_KEY and a JWT secret
uv sync                               # creates .venv with Python 3.12 and all dependencies
docker compose up -d postgres         # starts Postgres with the airflow and warehouse databases
uv run moringa-pipeline check-db      # confirms the pipeline can reach the warehouse
uv run moringa-pipeline migrate       # creates or upgrades the warehouse schema
```

## Running the pipeline

```bash
uv run moringa-pipeline extract                   # land new source files in the raw schema
uv run moringa-pipeline extract --source leads    # just one source
uv run moringa-pipeline transform                 # clean new batches into staging
uv run moringa-pipeline transform --full-refresh  # re-clean every batch, e.g. after a rule change
uv run moringa-pipeline load                      # upsert the star schema from staging
uv run moringa-pipeline check                     # data-quality checks
uv run moringa-pipeline run                       # extract, transform, load and check as one run
```

`extract` loads each file matching a source's pattern in `conf/pipeline.yaml` into
`raw.<source>` exactly as received, all columns as text, with its batch and record number.
- Files are identified by a SHA-256 hash of their contents, recorded in `ops.source_files`.
  Rerunning on the same files lands nothing. A new incremental file (e.g.
  `leads_2026-11-27.csv`) lands as a new batch.
- A file whose header doesn't match the configured columns, or which has a record with the
  wrong number of fields, fails the run and lands nothing.
- Each run is recorded in `ops.pipeline_runs`, with rows read and rows landed per source in
  `ops.step_metrics`. The two counts are checked against each other.

`transform` runs the cleaning rules below over each landed batch not yet transformed.
- Clean rows go to `staging.<source>`. Rows that fail a rule go to `ops.rejects` with a reason
  code, a detail and the raw record.
- Every batch reconciles: rows in raw = rows in staging + rows rejected, or the run fails.
- Each batch is written in one transaction, so a failed run leaves it pending for the retry.

`load` builds the warehouse (`dw`) from the current version of every staging record, and
upserts on natural keys.
- It recomputes the values that depend on other rows each time: which person a row belongs
  to, the program version valid on the event date, the intake a lead is attributed to, and
  the primary lead per person. An incremental file that changes one lead can therefore move
  "primary" to another lead.
- Only rows whose values changed are written. Running it twice on the same input writes
  nothing.
- The whole load is one transaction. A staging row that cannot find its dimension (for
  example an unknown intake) fails it, and the warehouse is left exactly as it was.
- The SQL is in `src/moringa_pipeline/sql/load/`, one file per table, run in name order. The
  last file refreshes the dashboard marts (`mart.*`) in the same transaction.

- Without `--run-id` a command is one whole run. With `--run-id <id>` it joins a run opened by
  the orchestrator, and leaves it open so a retried task can reuse it.

## Data cleaning rules

The rules live in `src/moringa_pipeline/transform/`, with the business mappings in
`conf/mappings.yaml`, so an alias can be added without changing code. Every source row ends
up in exactly one place: cleaned in `staging`, or quarantined in `ops.rejects`. Nothing is
dropped silently. A rejected row carries the reason code of the first rule it breaks, a
human-readable detail, and the original record as JSON.

### Normalisation

| Value | Rule | Examples from the data |
| --- | --- | --- |
| Email | Trim, lower-case, and remove a `+tag` from the part before `@` | `ROSE.OMONDI+promo@Mailbox.example` → `rose.omondi@mailbox.example` |
| Phone | Keep the digits and write as E.164 `+254` + 9 digits. Accepts `07…`, `7…`, `2547…`, `+254 7…`, and spaces or dashes | `0712-345-678`, `+254 712 345678` → `+254712345678` |
| Date | ISO `yyyy-mm-dd`; numeric dates are day first (`07/03/2026` = 7 March), unless the second number is over 12, which can only be month first (`12-21-2025` = 21 Dec); `5 Aug 2026` style | 197 `mm-dd-yyyy` and 545 `dd/mm/yyyy` dates in leads |
| Program | Match aliases ignoring case, spaces and punctuation, to a program lineage | `SE`, `Software Eng`, `Full-Stack Software Engineering` → `software-engineering` |
| Channel | Lead `source` matched to one of 9 channels | `FB`, `Facebook Ads`, `facebook` → Facebook; `Tik Tok` → TikTok |
| Campaign | Salesforce writes paid campaigns three ways; all resolve to `<channel> - <topic>`, as in `campaigns.csv` | `Facebook April - Data Science`, `facebook-data-science-2026-04`, `FB_Apr_DS` → `facebook-data-science` |
| Status, payment type, currency | Trim and change case | `ENROLLED `, `Refund`, `kes` → `enrolled`, `refund`, `KES` |
| Spend text | Read the number and the currency symbol | `Ksh 50,500` → 50500 KES; `$450` → 450 USD |
| Names, IDs | Trim and collapse repeated spaces | ` Rose  Mwangi ` → `Rose Mwangi` |

### Identity

A person is identified by normalised email, and by normalised phone when a lead has no email
(400 leads). A lead with no email whose phone is used by exactly one email person belongs
to that person (62 leads). The others are people identified by phone alone (336). Applications and payments always carry an email. Removing `+tags` matters here:
it is the only reason 391 payments' emails differed from their application's email, and
after normalising, every payment with a known application matches it exactly.

### Business rules

- **Currency.** Every amount is converted to KES with `conf/fx_rates.csv`, a static rate table:
  1 USD = 129 KES, the reference rate in `README_data.md`. Rates have a `valid_from` date, so
  dated rates can be added later. The original amount, currency and rate are kept next to the
  KES amount. Spend with a blank currency takes the currency of its symbol (`Ksh` → KES,
  `$` → USD); 84 rows.
- **Refunds.** They stay negative rows with type `refund`. Collected revenue is the sum of
  payments and refunds in KES, and a refund is never counted as a payment. A payment must be
  positive and a refund negative.
- **Campaigns.** A lead with no campaign (blank or `N/A`, 6,056 leads) takes its channel from
  its source. A campaign that is recognised decides the channel. Campaign text that matches
  no known format is kept, with the channel from source and `campaign_unmatched = true`
  (none in this data).
- **Duplicate leads** (same person, several lead records: 1,472 people, 3,010 records) are
  not removed here. The warehouse keeps every record and marks the latest per person as
  primary, so lead counts count people.
- **Unknown students.** 180 payments have a blank or unknown `application_id`. They are kept:
  the money was received. They count towards total collected revenue but cannot be assigned
  to an intake or program, and are reported as unallocated.
- **Missing spend months** are left missing, not set to zero.

### Reject reason codes

| Code | Sources | Rule | Rows in this data |
| --- | --- | --- | --- |
| `MISSING_KEY` | all extracts | The row's ID is blank | 0 |
| `INVALID_EMAIL` | leads | An email is given but is not a valid address | 0 |
| `NO_IDENTITY` | all extracts | No usable email (or phone, for leads) | 0 |
| `UNKNOWN_PROGRAM` | leads, applications, fees | Program matches no alias | 0 |
| `UNKNOWN_SOURCE` | leads | Source matches no channel | 0 |
| `UNKNOWN_INTAKE` | applications | Intake is not in `intakes.csv` | 0 |
| `INVALID_STATUS` | applications | Status is not applied, admitted, enrolled, rejected or withdrawn | 0 |
| `INVALID_DATE`, `INVALID_TIMESTAMP`, `INVALID_MONTH` | all | Date cannot be read, or does not exist | 0 |
| `FUTURE_DATE` | leads, applications, payments | Date is after the exercise's today (2026-11-20) | **20 applications** |
| `DECISION_BEFORE_APPLICATION` | applications | Decision date is before the application date | 0 |
| `INVALID_AMOUNT` | payments, spend, fees | Amount cannot be read, or is zero | 0 |
| `UNKNOWN_CURRENCY`, `CURRENCY_CONFLICT`, `NO_FX_RATE` | payments, spend | Currency missing or unknown, the symbol disagrees with the currency column, or no rate on that date | 0 |
| `INVALID_PAYMENT_TYPE`, `AMOUNT_SIGN_MISMATCH` | payments | Type is not payment or refund, or the sign does not match the type | 0 |
| `DUPLICATE_TRANSACTION` | payments | An identical copy of an earlier row with the same transaction ID; the first is kept | **284 payments** |
| `CONFLICTING_TRANSACTION` | payments | Copies of a transaction ID that disagree; all are held back for Finance | 0 |
| `UNKNOWN_CAMPAIGN` | spend | Campaign name does not match its channel column | 0 |
| `DUPLICATE_KEY`, `INVALID_INTAKE` | all | A repeat of an earlier row's key in the same file, or a malformed intake code | 0 |

The 20 future-dated applications were all applied in 2027, but decided in 2026, a year before
they were applied. The applied year looks one too high. They are quarantined rather than
corrected, because guessing a date would put a wrong date in the funnel without anyone
noticing. Admissions should confirm the dates, and the rows reload once the source is fixed.

Quarantining them has a knock-on effect: 34 payments (KES 1,802,500, 0.35% of net
collections) belong to 11 of those applications. The payments stay in total revenue, but
until the applications are fixed they cannot be assigned to an intake. With the 180 above,
214 payments are unallocated.

Rules for codes with no rows here still run on every load, and have unit tests in
`tests/transform/`.

## Data-quality checks and alerts

`check` (and the last step of `run`) runs the checks in
[`conf/dq_checks.yaml`](conf/dq_checks.yaml), our own small framework: each check is one SQL
query measuring a number, which passes when it is at or below a threshold. Adding a check is
a few lines of YAML.

| Kind | What it measures | Severity |
| --- | --- | --- |
| Keys | Nulls and duplicates in every fact's natural key and every dimension's key | critical |
| Referential integrity | Fact foreign keys with no matching dimension row | critical |
| Accepted values | Application status, payment type, currency, channel outside the allowed list | critical |
| Row-count reconciliation | Per source: raw rows = staging + rejected rows, and current staging rows = warehouse rows | critical |
| Reject rate | Share of a source's rows quarantined: over 5% is a warning, over 50% (a changed source format) is critical | warning / critical |
| Freshness | Days between the newest lead, payment and spend month and the business "today" | critical |
| Business rules | No future-dated facts; one primary lead per person | critical |
| Business rules | Enrolled without payment; payments for unadmitted applications; paid more than the fee (beyond KES 5 of rounding); unallocated share of collections; campaigns missing spend months; unrecognised campaign text | warning |

Every result is stored in `ops.dq_results` with the observed value, the threshold and
details. A check that errors (for example a broken query) counts as failed, never as passed.

**How a failure surfaces.** When a critical check fails, or any step raises:
1. The run fails. The command exits with status 1 and `ops.pipeline_runs.status` becomes
   `failed`, with the error message. Airflow sees the failed task.
2. An alert is posted to Slack through the incoming webhook in `SLACK_WEBHOOK_URL`. It names
   the environment, the run ID, the error and the failed checks. Without a webhook (local,
   CI) the alert is written to the log instead, so nothing is sent by accident. A broken
   webhook is logged and never hides the original failure.
3. The dashboard reads `ops.pipeline_runs` and `ops.dq_results`, so every page shows the last
   run's status and when the data was last refreshed.

Warnings are recorded and logged, and the run carries on. On the provided data, all 55
checks pass except one warning: 11 campaigns have no spend reported for some months.

## Analytical queries

Five queries against the warehouse answer the business questions. They are in
[`src/moringa_pipeline/sql/queries/`](src/moringa_pipeline/sql/queries/), each with its metric
definitions in a header comment. They use CTEs throughout, and window functions for the
rolling cost, the cumulative revenue and the duplicate ranking. Print any of them with:

```bash
uv run moringa-pipeline query           # list the queries
uv run moringa-pipeline query q1        # or q1_funnel; --limit N rows (default 60)
```

| Query | Question | Key definitions |
| --- | --- | --- |
| `q1_funnel` | Leads, applications, admitted and paid per intake and program, with step conversion rates | Leads are people (primary lead), by attributed intake. Admitted includes enrolled and withdrawn. Paid means at least one payment; refunds are not payments. A total row per intake via `GROUPING SETS` |
| `q2_marketing_cost` | Cost per lead and per enrolled student by paid channel and month, with a 3-month rolling figure | Enrolments credited to the month the lead was created. Rolling = 3-month spend ÷ 3-month leads, weighted by volume. Months with incomplete spend are flagged, not treated as zero |
| `q3_revenue` | Collected revenue against expected fees per intake, in KES, net of refunds | Expected = fees of enrolled students, at the fee valid on the application date. Withdrawn students' retained payments are shown separately. Unallocated payments get their own row |
| `q4_time_to_convert` | Days from first lead to application to first payment: median and 90th percentile by program | Per person: earliest lead record, first application, first payment. `percentile_cont` for median and p90 |
| `q5_duplicate_leads` | Duplicate leads by normalised email, keeping the most recently updated | `row_number()` over each email, newest `updated_at` first. Same choice as `fct_lead.is_primary` |

Each query has an integration test with answers worked out by hand from the small fixture
(`tests/integration/test_queries.py`).

## Performance

At 1M lead rows (generated with `uv run moringa-pipeline scale-data`), the full pipeline runs
in about 12 minutes. The slowest query, the funnel, went from 6 hours (measured) to 2.8 s through a
partial index and a query rewrite, and to 10 ms when read from the `mart.funnel` materialised
view the dashboard uses. Six marts, refreshed inside every load's transaction, keep each
dashboard view fast. Plans, timings and trade-offs are in
[docs/performance.md](docs/performance.md).

## Orchestration

**Choice: Airflow.** The DAG [`airflow/dags/moringa_pipeline.py`](airflow/dags/moringa_pipeline.py)
runs every Monday at 06:00 Nairobi time, replacing the Monday rebuild the BI Analyst does by
hand. Airflow was chosen over cron because it gives per-step retries, a history of every
run and task with its logs, and built-in backfills, all of which cron would need custom
work for. Prefect and Dagster would also do the job, but Airflow is the most common choice
in teams like Moringa's and was already in the local stack.

```
migrate → start_run → extract → transform → load → check → finish_success
                    (any of these fails for good) ──────────→ finish_failed
```

- **One task per pipeline step.** Each task runs a `moringa-pipeline` command from the
  pipeline's own virtual environment inside the Airflow image (`/opt/pipeline/.venv`, built by
  [`docker/airflow/Dockerfile`](docker/airflow/Dockerfile)). Airflow and the pipeline pin
  different library versions, so keeping them apart means neither can break the other, and
  each task is the same command you can run by hand.
- **One run ID.** The Airflow run ID is the pipeline run ID, so `ops.pipeline_runs`,
  `ops.step_metrics`, `ops.rejects` and `ops.dq_results` line up with the DAG run in the UI.
- **Retry policy.** Each step retries twice, 5 and then 10 minutes apart (exponential
  backoff, capped at 30 minutes), with a 30-minute timeout per attempt. This covers transient
  failures such as the database restarting. Every step is idempotent, so a retry is always
  safe. `check` never retries: a failed data-quality check is a data problem, and a rerun
  would give the same answer. `max_active_runs=1` stops two runs writing the same tables, and
  `catchup=False` skips missed Mondays, because one run of full extracts brings everything up
  to date.

**How a failure surfaces.** A failing step records its error on the run, which stays open
so Airflow can retry the step, and it does not alert yet. Once the step has failed for good,
`finish_failed` (trigger rule `one_failed`) does three things:
1. Marks the run `failed` in `ops.pipeline_runs`, with the error. The dashboard reads this
   table.
2. Sends **one** Slack alert with the run ID, the error and any failed critical checks: one
   message per failed run, not one per retry.
3. Leaves the DAG run itself marked failed in Airflow.

This was tested by injecting a warehouse row with no source record. `check` failed on
`row_count_match:leads`, the run was marked failed, and the alert read:

> 🚨 **Moringa pipeline run failed** (local) — Run: `manual__2026-11-30T18:35:03…` —
> Error: check: DataQualityError: 1 critical data-quality check(s) failed:
> row_count_match:leads (observed 1.0, max 0)

**Running it.**

```bash
docker compose up -d --build         # also runs airflow-init first
# UI: http://localhost:8080 (airflow / airflow). The DAG starts paused: unpause it, or
docker compose run --rm airflow-cli airflow dags test moringa_admissions_pipeline
```

**Backfilling 12 months of history safely.**
1. **Rehearse.** Take a database snapshot first, and run the backfill in staging before
   production. Pause the weekly schedule so no regular run interleaves.
2. **Land oldest first.** Put the monthly history extracts in the data folder (e.g.
   `leads_2025-12.csv` … `leads_2026-11.csv`) and land them in date order. Each file becomes
   its own batch, and `staging.current_*` lets the newest batch win, so landing order must
   match history order. Rows that repeat across months simply update in place, because loads
   upsert on natural keys and are idempotent.
3. **One month per run.** Run the steps once per month, with `AS_OF_DATE` set to that month's
   end, so the future-date and freshness checks judge each month against its own "today".
4. **Gate on the checks.** Do not move to the next month until a month's run passes, and
   compare its row counts with the source system's monthly totals.

If a month fails, fix the source and rerun that month. Nothing before it needs to be
redone. Re-transforming after a cleaning-rule change is
`moringa-pipeline transform --full-refresh` followed by `load`.

## Dashboard

A Flask app serves the Plotly Dash dashboard at `/dashboard/` (`src/moringa_bi/`).

```bash
docker compose up -d dashboard    # http://localhost:8050, gunicorn (docker/app/Dockerfile)
uv run moringa-dashboard          # or the development server, from the checkout
```

The container is published on `127.0.0.1` only and reads passwords and the session key
from `.env`; `conf/dashboard_users.yaml` is mounted, so account changes need only
`docker compose restart dashboard`.

| Account (demo passwords in `.env.example`) | Role | Views |
| --- | --- | --- |
| `admissions` / `admissions-demo` | admissions | Admissions funnel, Marketing efficiency |
| `finance` / `finance-demo` | finance | the above, plus Revenue |
| `admin` / `admin-demo` | admin | all |

- **Views.**
  - *Admissions funnel:* stage counts and conversion, by program, channel, intake and program,
    and time to convert (median and 90th-percentile days, lead → application → first payment).
  - *Marketing efficiency:* cost per lead and per enrolled student by channel and month,
    monthly or 3-month rolling.
  - *Revenue:* expected, collected and outstanding fees by intake, and net collections by
    month, in KES.
- **Shared filters** (date range, intake, program) sit in one row above every view, and keep
  their values when you switch views. The marketing view follows the date range only,
  because spend is reported per channel and month, and says so on the page.
- **Data status on every page:** when the data was last refreshed (the last successful
  pipeline run), the latest run's result, and any failed data checks.
- **Data-access layer.** All SQL is in `src/moringa_bi/data.py`; callbacks only call it. It
  reads the pre-aggregated marts and caches results per filter combination. The cache key
  includes the latest successful run, so a new load shows at once. At 1M rows, every view
  renders in at most 1.0 s without the cache, and about 0.2 s with it.
- **Usable by non-specialists.** Stat tiles lead each view. Each chart has a "Show the
  numbers as a table" view. Empty selections explain how to widen them. Data reloads keep
  the previous charts on screen, dimmed. Light and dark themes follow the computer's
  setting, with a header button to switch.
- **Access control.** Users sign in. Roles are in `conf/dashboard_users.yaml`, and passwords
  come from environment variables, never from Git. The role check runs on the server for
  every page and data request, so revenue data is never queried for a non-finance user, not
  merely hidden. **Single sign-on hook:** `DASHBOARD_AUTH_MODE=header` trusts an
  authenticating proxy (e.g. oauth2-proxy in front of Google Workspace or Microsoft Entra
  ID) that passes `X-Forwarded-User` and `X-Forwarded-Groups`; `sso_groups` maps the
  identity provider's groups to roles.

Tests (`tests/integration/test_dashboard.py`) cover sign-in, role enforcement, SSO headers,
filters, empty states, both themes, and that the dashboard's numbers equal the analytical
queries'.

## Schema

The warehouse schema is a set of numbered SQL migrations in
`src/moringa_pipeline/sql/migrations/`. `migrate` applies the pending ones and records them,
with checksums, in `ops.schema_migrations`. To change the schema, add a new file rather than
editing an applied one. The design is described in [docs/data_model.md](docs/data_model.md).

Configuration lives outside the code: connection details and paths come from environment
variables (or `.env`), and what the pipeline processes comes from `conf/pipeline.yaml`.
`uv run moringa-pipeline show-config` prints the resolved settings with the password masked.

## Tests and linting

```bash
uv run pytest                         # run the test suite
uv run ruff check . && uv run ruff format --check .
```

Integration tests (marked `integration`) use a separate `warehouse_test` database, which the
compose Postgres creates on first start. They wipe and rebuild its schema on each run, and are
skipped if it is unreachable. Run only the fast unit tests with `uv run pytest -m "not integration"`.

CI (`.github/workflows/ci.yml`) runs on every push and pull request, in two parallel jobs:
1. **Lint and test:** the same commands as above, against a Postgres service container.
   It fails instead of skipping if the database is missing.
2. **Images:** builds both images, imports the DAGs inside the real Airflow image
   (`docker/airflow/check_dags.py`), then starts the stack from an empty database with
   `docker compose up` and runs `scripts/smoke_test.sh` against it.

## Release and rollback

**Versions.** A release is a Git tag `vX.Y.Z` matching `version` in `pyproject.toml`
(semantic versioning: a minor version adds things, a major version changes a definition a
report depends on). Every release is one commit, one pair of images, one set of migrations.

**Releasing.**
1. Merge to `main` with CI green. Bump `version` in `pyproject.toml` in the same pull request.
2. Tag and push: `git tag v0.2.0 && git push origin v0.2.0`.
3. `.github/workflows/release.yml` runs the full CI again on the tag, then publishes
   `ghcr.io/kabachia/data-ingestion-pipeline/app:0.2.0` and `.../airflow:0.2.0` and creates
   a GitHub release with generated notes. It refuses a tag that does not match the version.
4. Deploy by pinning the images, then check:
   ```bash
   pg_dump -Fc warehouse > warehouse_before_0.2.0.dump      # a restore point
   APP_IMAGE_NAME=ghcr.io/kabachia/data-ingestion-pipeline/app:0.2.0 \
   AIRFLOW_IMAGE_NAME=ghcr.io/kabachia/data-ingestion-pipeline/airflow:0.2.0 \
     docker compose pull && docker compose up -d --no-build
   scripts/smoke_test.sh
   ```
   (Set the two image names in `.env` on the server so later restarts keep them.)
   `pipeline-init` applies the new migrations before the dashboard starts. Images are
   never tagged `latest`, so a host always runs a version someone chose.

**Rules that make rollback safe.**
- **Migrations are forward-only and backward compatible** (expand, then contract): a
  release may add tables, columns, indexes and views, but must not drop or rename anything
  the previous release reads. Removing something takes two releases: stop using it, then
  drop it. So the previous release's code always runs against the newer schema. On start it
  logs `database has migrations this code does not know`, which is expected after a rollback.
- **Applied migrations never change** (checksums in `ops.schema_migrations` enforce it). A
  bad migration is undone by a new one.
- **Loads are idempotent**, so any run can be repeated after a rollback without duplicating
  data.

**Rolling back.**
1. Point the image names back at the previous version and restart:
   `APP_IMAGE_NAME=.../app:0.1.0 AIRFLOW_IMAGE_NAME=.../airflow:0.1.0 docker compose up -d --no-build`,
   then `scripts/smoke_test.sh`. This takes about a minute, and nothing in the database
   has to change.
2. If the bad release also wrote wrong data (for example a cleaning rule bug), rebuild the
   derived layers with the old code: `moringa-pipeline transform --full-refresh` then `load`.
   Raw data is never modified, so this always gets back to a correct warehouse.
3. Only if a migration itself damaged data: restore the `pg_dump` taken before the
   release, then rerun the pipeline to pick up files that arrived since.
4. Record what happened, and fix forward in a new release.
