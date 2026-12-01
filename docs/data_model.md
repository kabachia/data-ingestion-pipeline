# Data model

The warehouse is a star schema in PostgreSQL 16. It answers four business questions:

1. Funnel volumes and conversion by intake, program and channel.
2. Cost per lead and per enrolled student, by channel.
3. Collected revenue against expected fees, by intake, in KES.
4. Time from first contact to application to first payment.

The DDL lives in [`src/moringa_pipeline/sql/migrations/`](../src/moringa_pipeline/sql/migrations/)
and is applied with `uv run moringa-pipeline migrate`.

## Layers

| Schema | Purpose | Written by |
| --- | --- | --- |
| `raw` | Source files exactly as received, every column as text, plus batch and record number. Each landed file is one batch in `ops.source_files`, identified by content hash | Extract step |
| `staging` | Typed, cleaned and normalised rows, still at source grain | Transform step |
| `ops.rejects` | Rows that failed a cleaning rule, with a reason code and the original record | Transform step |
| `ref` | Small reference data kept in the repo (FX rates) | Load step |
| `dw` | Conformed dimensions and fact tables (this document) | Load step |
| `mart` | Materialised views pre-aggregated for the dashboard (`funnel`, `lead_cohorts`, `spend_monthly`, `revenue`, `collections_daily`, and `journey`, one row per applicant for time to convert); see [performance.md](performance.md) | Refreshed at the end of every load |
| `analytics` | Views for analysts with no personal data: `analytics.person` gives keyed tokens instead of email, phone and name; see [governance.md](governance.md) | Views; always current |
| `private` | The pseudonymisation key and the logged re-identification function. Readable by the owner only | Created once by migration V010 |
| `ops` | Pipeline runs, per-step row counts, data-quality results, applied migrations | Every step |

Source data is never changed in place. Each layer is rebuilt from the one before it, so any
warehouse number can be traced back to a raw row.

## ER diagram

```mermaid
erDiagram
    dim_date ||--o{ fct_lead : "created on"
    dim_person ||--o{ fct_lead : "is"
    dim_program ||--o{ fct_lead : "interested in"
    dim_campaign ||--o{ fct_lead : "came from"
    dim_intake ||--o{ fct_lead : "attributed to"

    dim_date ||--o{ fct_application : "applied / decided on"
    dim_person ||--o{ fct_application : "applies"
    dim_program ||--o{ fct_application : "for"
    dim_intake ||--o{ fct_application : "for"

    dim_date ||--o{ fct_payment : "paid on"
    dim_person ||--o{ fct_payment : "pays"
    dim_program ||--o{ fct_payment : "towards"
    dim_intake ||--o{ fct_payment : "towards"

    dim_date ||--o{ fct_campaign_spend : "month"
    dim_campaign ||--o{ fct_campaign_spend : "spent on"

    fct_lead {
        bigint lead_key PK
        text lead_id UK "Salesforce ID"
        bigint person_key FK
        int program_key FK "nullable"
        int campaign_key FK
        smallint intake_key FK "nullable"
        int created_date_key FK
        timestamp updated_at
        bool is_primary "latest record per person"
    }
    fct_application {
        bigint application_key PK
        text application_id UK
        text lead_id "degenerate"
        bigint person_key FK
        int program_key FK
        smallint intake_key FK
        int applied_date_key FK
        int decision_date_key FK "nullable"
        text status
        bool is_admitted "generated"
        bool is_enrolled "generated"
    }
    fct_payment {
        bigint payment_key PK
        text transaction_id UK
        text application_id "degenerate"
        bigint person_key FK
        int program_key FK "nullable"
        smallint intake_key FK "nullable"
        int payment_date_key FK
        text payment_type "payment or refund"
        numeric amount_original
        char currency_original
        numeric amount_kes "negative for refunds"
    }
    fct_campaign_spend {
        bigint campaign_spend_key PK
        int campaign_key FK
        int month_start_date_key FK
        numeric spend_original
        char currency_original
        numeric spend_kes
    }
    dim_person {
        bigint person_key PK
        text identity_key UK "email:... or phone:..."
        text email_normalised
        text phone_e164
        text full_name
    }
    dim_program {
        int program_key PK
        text program_lineage "stable across renames"
        text program_name
        numeric fee_kes
        date valid_from
        date valid_to "exclusive"
        bool is_current
    }
    dim_campaign {
        int campaign_key PK
        text campaign_code UK
        text campaign_name
        text channel
        bool is_paid
        bool is_placeholder
    }
    dim_intake {
        smallint intake_key PK
        text intake_code UK "2026-05"
        date start_date
    }
    dim_date {
        int date_key PK "yyyymmdd"
        date calendar_date
        text year_month
        date month_start
    }
```

The `ops` tables (`pipeline_runs`, `step_metrics`, `dq_results`, `rejects`) are left out of the
diagram. Every dimension and fact row carries `_run_id`, a foreign key to `ops.pipeline_runs`.

## Fact tables and their grain

| Table | Business process | Grain | Natural key |
| --- | --- | --- | --- |
| `fct_lead` | Lead capture (Salesforce) | One row per lead record | `lead_id` |
| `fct_application` | Admissions | One row per application | `application_id` |
| `fct_payment` | Fee collection (Finance) | One row per transaction line, after removing duplicate transaction IDs | `transaction_id` |
| `fct_campaign_spend` | Marketing spend | One row per campaign per calendar month | `(campaign_key, month_start)` |

Each grain is also stored as a table comment (`COMMENT ON TABLE`), and a test checks that
every fact table has one.

## Design decisions

**Duplicate leads are kept, not deleted.** `fct_lead` holds every Salesforce record.
`is_primary` marks the most recently updated record for each person. Lead counts use
`is_primary = true`, and the original duplicates stay available for audit.

**Persons are resolved across all sources.** `dim_person` is keyed on normalised email,
falling back to normalised phone in E.164 format (`+2547…`) when a row has no email.
`identity_key` records which of the two was used. A lead with no email is linked to an email
person when exactly one email person's leads use the same phone, and becomes a person of its
own otherwise (an ambiguous phone is never guessed). The person's name and phone come from
their most recently updated lead. Leads, applications and payments all
point at the same person, which is how the funnel follows one person from lead to payment.
Applications reach leads through the person, and `lead_id` is kept only as a degenerate
dimension, because 240 applications have a blank (113) or unknown `lead_id`.

**Program renames use a Type 2 slowly changing dimension.** Software Engineering became
Full-Stack Software Engineering on 2026-03-01, and its fee changed with it.
- Each version is its own `dim_program` row, valid from `valid_from` up to but not including
  `valid_to`.
- Facts point at the version valid on the event date: `created_date` for leads, `applied_date`
  for applications. Revenue then uses the fee that applied at that date.
- Funnel reports group by `program_lineage`, which stays the same across a rename, so the two
  names report as one program.
- An exclusion constraint stops two versions of the same program from overlapping in time,
  and a partial unique index allows only one current version per program.

Type 1 (overwrite the name) was rejected because it would lose the fee history.

**Every lead gets a channel.** About 30% of leads have no campaign (blank or `N/A`). Instead
of a null foreign key, `dim_campaign` has one placeholder row per channel ("(no campaign)",
`is_placeholder = true`). The lead's channel then comes from its normalised source, and
channel reports never lose leads to a null.

**Money is stored twice.** Payments and spend keep the original amount and currency plus
`amount_kes` and the rate used (`fx_rate_to_kes`). Totals use `amount_kes`, and a change of
exchange-rate policy can be recomputed from the original values. Rates live in `ref.fx_rate`
with a validity date, so a dated rate table can replace the single static rate (129 KES per
USD) later.

**Refunds are negative rows, not a status.** A check constraint forces payments to be
positive and refunds to be negative. Summing `amount_kes` gives collected revenue net of
refunds, and counting `payment_type = 'payment'` never counts a refund as a new payment.

**Admission flags are generated columns.** `is_admitted` (status admitted, enrolled or
withdrawn) and `is_enrolled` are computed by Postgres from `status`, so the definition used
by every query and by the dashboard lives in one place. Per `README_data.md`, withdrawn means
admitted and then withdrew.

**Missing spend months are not zero.** `fct_campaign_spend` has no row for a month with no
reported spend. Queries must treat such a month as unknown, not as free.

**Load-friendly keys.** Each fact has a surrogate key plus a unique natural key. Loads upsert
on the natural key and only write rows whose values changed, so a rerun writes nothing.
`_source_row_hash` records the cleaned source row each fact came from.

**Lead intake attribution** follows `README_data.md`: a lead belongs to the first intake whose
start date is at least 14 days after the lead was created. A lead created too late for any
known intake has no intake (`intake_key` null) until a later intake is added.

## Naming conventions

| Pattern | Meaning | Example |
| --- | --- | --- |
| `dim_<entity>` / `fct_<process>` | Dimension / fact table | `dim_program`, `fct_payment` |
| `<entity>_key` | Surrogate key generated by the warehouse | `person_key` |
| `<entity>_id`, `<entity>_code` | Identifier from a source system or business code | `lead_id`, `intake_code` |
| `<event>_date`, `<event>_date_key` | Calendar date, and its `dim_date` key (yyyymmdd) | `applied_date`, `applied_date_key` |
| `<event>_at` | Timestamp | `updated_at` |
| `*_kes` | Amount in Kenyan shillings | `amount_kes`, `fee_kes` |
| `*_original` | Value as it arrived, before conversion | `amount_original` |
| `is_*`, `has_*` | Boolean flag | `is_primary`, `has_matching_lead` |
| `_*` | Pipeline lineage column, not business data | `_run_id`, `_loaded_at` |
| `ix_*`, `ux_*` | Index, unique index | `ix_fct_lead_person` |

Every name is lower-case snake case. Status and type values are stored lower-case (`enrolled`,
`refund`).

## Data dictionary

### dw.fct_lead
| Column | Type | Description |
| --- | --- | --- |
| `lead_key` | bigint | Surrogate key |
| `lead_id` | text | Salesforce lead ID, unique |
| `person_key` | bigint | The person (`dim_person`) |
| `program_key` | int | Program of interest, version valid on `created_date`. Null if none stated |
| `campaign_key` | int | Campaign, or the "(no campaign)" placeholder for the lead's channel |
| `intake_key` | smallint | Attributed intake: the first whose start date is at least 14 days after `created_date`. Null if none |
| `created_date` / `created_date_key` | date / int | Date the lead was created |
| `updated_at` | timestamp | Last update in Salesforce, Nairobi local time. Used to choose the primary record |
| `lead_source` | text | Normalised source, e.g. Facebook, Organic, Referral |
| `is_primary` | boolean | True for the most recently updated record of each person |

### dw.fct_application
| Column | Type | Description |
| --- | --- | --- |
| `application_key` | bigint | Surrogate key |
| `application_id` | text | Admissions tool ID, unique |
| `lead_id` | text | Lead ID as given in the source. May be blank or not match any lead |
| `has_matching_lead` | boolean | True if `lead_id` exists in the lead extract |
| `person_key` | bigint | The applicant |
| `program_key` | int | Program applied to, version valid on `applied_date` |
| `intake_key` | smallint | Intake applied to, taken from the application |
| `applied_date` | date | Date of application |
| `decision_date` | date | Date of the admissions decision. Null while awaiting one |
| `status` | text | `applied`, `admitted`, `enrolled`, `rejected` or `withdrawn` |
| `is_admitted` | boolean | Generated: status is admitted, enrolled or withdrawn |
| `is_enrolled` | boolean | Generated: status is enrolled |

### dw.fct_payment
| Column | Type | Description |
| --- | --- | --- |
| `payment_key` | bigint | Surrogate key |
| `transaction_id` | text | Finance transaction ID, unique after de-duplication |
| `application_id` | text | Application the payment is for, as given. May be blank or unknown |
| `has_matching_application` | boolean | True if `application_id` exists in the application extract |
| `person_key` | bigint | The payer, from the normalised `student_email` |
| `program_key`, `intake_key` | int, smallint | From the linked application. Null if there is no match |
| `payment_date` | date | Date of the transaction |
| `payment_type` | text | `payment` or `refund` |
| `amount_original`, `currency_original` | numeric, char(3) | Amount and currency (KES or USD) as received. Refunds are negative |
| `fx_rate_to_kes` | numeric | Rate used, from `ref.fx_rate` |
| `amount_kes` | numeric | `amount_original × fx_rate_to_kes`. Refunds are negative |

### dw.fct_campaign_spend
| Column | Type | Description |
| --- | --- | --- |
| `campaign_key` | int | The campaign |
| `month_start` / `month_start_date_key` | date / int | First day of the spend month |
| `spend_original`, `currency_original` | numeric, char(3) | Spend parsed from text such as "Ksh 50,500" or "$450" |
| `fx_rate_to_kes`, `spend_kes` | numeric | Rate used, and spend in KES |

### dw.dim_person
| Column | Type | Description |
| --- | --- | --- |
| `person_key` | bigint | Surrogate key |
| `identity_key` | text | `email:<normalised email>`, or `phone:<E.164 phone>` when there is no email. Unique |
| `identity_type` | text | `email` or `phone` |
| `email_normalised` | text | Lower-cased, trimmed email. **PII** |
| `phone_e164` | text | Phone as `+2547XXXXXXXX`. **PII** |
| `full_name` | text | Name from the primary lead record. **PII** |
| `first_seen_date` | date | Earliest date the person appears in any source |

### dw.dim_program (Type 2 SCD)
| Column | Type | Description |
| --- | --- | --- |
| `program_key` | int | Surrogate key, one per version |
| `program_lineage` | text | Stable program code, the same across renames |
| `program_name` | text | Name valid during this version |
| `fee_kes` | numeric | Fee during this version, from `program_fees.csv` |
| `valid_from`, `valid_to` | date | Validity period. `valid_to` is exclusive, and `9999-12-31` means open-ended |
| `is_current` | boolean | True for the version valid today |

### dw.dim_campaign
| Column | Type | Description |
| --- | --- | --- |
| `campaign_key` | int | Surrogate key |
| `campaign_code` | text | Normalised name used to match Salesforce and marketing spellings |
| `campaign_name` | text | Display name |
| `channel` | text | Marketing channel, e.g. Facebook, Google Ads, Organic |
| `is_paid` | boolean | True for channels that have spend |
| `is_placeholder` | boolean | True for the "(no campaign)" row of a channel |

### dw.dim_intake and dw.dim_date
`dim_intake` has one row per cohort: `intake_code` (`2026-05`), `intake_name` (`May 2026`) and
`start_date`. `dim_date` has one row per day from 2020 to 2030. Its key is `yyyymmdd`, and its
attributes are year, quarter, month, `year_month`, `month_start`, ISO week, ISO day of week
and a weekend flag.

### ref.fx_rate
`currency`, `valid_from`, `rate_to_kes` and `rate_source`. One row per currency per validity
start. KES has a rate of 1. USD uses 129, the suggested rate in `README_data.md`.
