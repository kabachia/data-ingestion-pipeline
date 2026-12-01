# Governance and privacy

The pipeline processes personal data about prospective and current students: names,
emails, phone numbers, what they applied for and what they paid. This document covers how
the design protects it. Where something is designed but not built, it says so.

**Where personal data is.** Only in `raw.*` (files as received), `staging.*` (cleaned),
`ops.rejects` (rows set aside, with their raw record) and `dw.dim_person`. The fact
tables, the dashboard marts and the analyst views hold a surrogate `person_key` and
nothing else about the person. The pipeline logs carry run IDs and row counts, never
record contents (checked: no email address appears in pipeline, dashboard or Airflow logs).

## 1. Kenya Data Protection Act 2019 and ODPC principles

| Principle (DPA s.25 unless noted) | How the design reflects it |
| --- | --- |
| **Lawful, fair, transparent**; purpose limitation | Data is used for admissions and fee collection, the purposes it was collected for. The dashboard shows counts and money, never individuals. New uses (e.g. marketing to past applicants) need their own lawful basis, not this pipeline. |
| **Data minimisation** | Names reach `dim_person` only for re-identification; nothing downstream needs them. Analysts get tokens instead of contact details (§2). Payments keep no card or bank details because the source has none. |
| **Accuracy** | Normalisation and de-duplication rules (README, *Data cleaning rules*); bad rows are quarantined with a reason rather than guessed at; data-quality checks on every run. |
| **Storage limitation** | Proposed retention, to agree with Legal and Finance: raw files and `raw.*` 13 months (long enough to reprocess a year); leads who never applied, personal details removed after 24 months without contact; applications and payments as long as Finance must keep financial records (at least 5 years under the Tax Procedures Act), with contact details removed once no longer needed. A monthly job would enforce it; **not built yet**. |
| **Integrity and confidentiality** | Secrets only in environment variables, none in Git; dashboard sign-in with roles; database roles (§3); dashboard bound to localhost unless behind a proxy; TLS and encrypted storage in the cloud design. |
| **Privacy by design and default** (s.41) | Pseudonymised views are the default way in for analysts; personal data is reachable only by the pipeline's own role and, through a logged function, by a data steward. |
| **Data subject rights** (s.26, s.40) | Access, correction and erasure are possible because every row is traceable to its person and source file (§5). |
| **Accountability** | Moringa registers with the ODPC as a data controller; a DPIA (s.31) before moving to a cloud region outside Kenya, which is a cross-border transfer (s.48–50); breaches reported to the ODPC within 72 hours (s.43). Re-identifications are logged. |

## 2. Pseudonymisation for analysts

**Technique: keyed hashing (HMAC-SHA256) with a secret key**, after normalisation. Built and
tested: `src/moringa_pipeline/sql/migrations/V010__pseudonymised_access.sql`,
`tests/integration/test_governance.py`.

- **Why not a plain hash.** Emails and phone numbers are guessable. Kenya has about 10⁹
  possible mobile numbers, and anyone can hash them all in minutes and look up every
  `sha256(phone)`. Hashing with a secret key defeats that: without the key, a guess cannot
  be turned into a token. A random salt per row would also stop it, but would give the same
  person a different value in every row, which breaks counting and joins.
- **What analysts use.** `analytics.person` replaces `dim_person`: a `person_token`,
  `email_token` and `phone_token` instead of contact details, and no name. Facts and marts
  join on `person_key` as before, so funnel, marketing and revenue figures need no personal
  data at all:

  ```sql
  -- How many people enquired more than once (the duplicate-leads question), without emails:
  select count(*) from (
      select a.email_token
      from dw.fct_lead l join analytics.person a using (person_key)
      group by a.email_token having count(*) > 1
  ) d;
  ```
- **Trade-offs.** De-duplication still works because tokens are computed after
  normalisation (case and "+tags" already removed). Analysts cannot fuzzy-match on tokens
  (e.g. a typo in an email); identity resolution stays inside the pipeline, which sees the
  real values. Rotating the key changes every token, so long-term studies must use
  `person_key`. Anyone holding the key can again test guesses, so the key lives in a
  secret manager in production (in this local build it is a table only the owner can read).
- **Re-identification.** A member of `pii_steward` calls
  `private.reidentify(token, reason)`. It refuses a call without a reason, and records who
  asked, when, why and whether it matched in `ops.reidentification_log`. A caller who
  rolls back their transaction also rolls back that row, so the record that cannot be
  undone is the database server's statement log, switched on for `pii_steward` by
  `sql/admin/roles.sql` (pgaudit or Cloud SQL audit logs in production).

## 3. Who sees finance data, and how it is enforced

Payment amounts, fees owed and collections are for **Finance** (and leadership, through
Finance's views). Admissions needs to know *whether* someone paid, not how much.

- **In the app:** the Revenue page and its data are served only to roles listed for
  `revenue` in `conf/dashboard_users.yaml`. The check runs on the server for every page and
  data request, so an admissions user's request for revenue is refused before any query
  runs; the link is also hidden. Tested in `tests/integration/test_dashboard.py`.
- **In the database** (`sql/admin/roles.sql`, tested in CI): `bi_admissions` can read the
  facts and marts it needs, and `dw.fct_payment` **without its amount columns** (column-level
  grants). `bi_finance` adds amounts, `mart.revenue` and `mart.collections_daily`. Neither
  can read `dim_person`, raw or staging data, or the rejects.
- **Not yet:** the dashboard itself connects as the pipeline's owner role. Next step: a
  `dashboard_app` login role that is a member of both groups and runs `SET ROLE` per
  request, so the database also enforces the app's decision.

## 4. A data-quality incident that has reached leadership

**Detect.** Critical checks run after every load and alert to Slack; failures and warnings
show on every dashboard page. Today the checks run after the load commits, so bad data can
be on the dashboard by the time they fail; the page says so. Other signals: a weekly
reconciliation of *All collections* against Finance's ledger, and users reporting through
the user guide's steps.

**First three actions.**
1. **Contain:** pause the Airflow DAG so the next run does not build on bad data; tell
   leadership which figures are affected and since when, before they hear it elsewhere.
2. **Scope:** find the run and source file (`ops.pipeline_runs`, `ops.source_files`,
   `ops.step_metrics`, `ops.dq_results`) and which pages and decisions used the figures.
3. **Correct:** remove or replace the bad batch, rebuild the warehouse from the raw layer
   (`transform --full-refresh`, then `load`), rerun the checks, confirm with the reporter,
   then announce the corrected figures.

**Stop it recurring.** Add a check (and a test fixture) that would have caught it; move
critical checks before the commit so failing data is never published; write a short
blameless review with the owner of the source system.

## 5. "Please delete everything you hold about me"

**Search.** Normalise the email they wrote from (and any other they give) exactly as the
pipeline does, and their phone to E.164; find their `person_key` through `dim_person`,
which already links rows with no email by phone. From that key, list every lead,
application and payment, then the raw files, staging rows and rejects with the same
values, and any backups and dashboard caches holding them.

**Delete or keep.** Delete leads, contact details, name, staging and raw rows, and rejects.
Payments are financial records Finance must keep: keep amount, date and transaction ID,
detached from the person (person replaced by an anonymous key). Caches expire within ten
minutes; backups age out under their retention, and a restored backup reapplies erasures.

**Never reload.** Add their tokens (§2) to a suppression list that transform checks,
rejecting matching rows with reason `ERASED_SUBJECT`. The list holds tokens, not contact
details. *Designed, not built.*

**Prove it.** A signed record of the request ID, the tables searched, row counts before and
after, and a rerun of the same search returning zero: evidence without the data itself.
