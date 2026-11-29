-- Fact tables: one per business process (lead capture, application, payment, campaign spend).
--
-- Each fact has a surrogate key and a unique natural key from the source, so loads can
-- upsert on the natural key. _source_row_hash is a hash of the cleaned source row; a reload
-- only updates a row when the hash changes. Foreign-key columns are indexed because
-- Postgres does not index them automatically.

-- ---------------------------------------------------------------------------
-- fct_lead. Grain: one row per lead record in the Salesforce export (lead_id).
-- Duplicate leads for the same person are kept, and is_primary marks the most recently
-- updated record per person. Lead counts use is_primary = true.
-- ---------------------------------------------------------------------------
create table dw.fct_lead (
    lead_key            bigint generated always as identity primary key,
    lead_id             text not null unique,
    person_key          bigint not null references dw.dim_person (person_key),
    program_key         integer references dw.dim_program (program_key),     -- program of interest, version valid on created_date
    campaign_key        integer not null references dw.dim_campaign (campaign_key),
    intake_key          smallint references dw.dim_intake (intake_key),     -- first intake starting >= 14 days after created_date
    created_date_key    integer not null references dw.dim_date (date_key),
    created_date        date not null,
    updated_at          timestamp not null,          -- source has no time zone; Nairobi local time (EAT)
    lead_source         text not null,               -- normalised source, e.g. Facebook, Organic
    is_primary          boolean not null,            -- latest record for this person
    _source_row_hash    text not null,
    _run_id             text not null references ops.pipeline_runs (run_id),
    _loaded_at          timestamptz not null default now()
);
create index ix_fct_lead_person on dw.fct_lead (person_key);
create index ix_fct_lead_program on dw.fct_lead (program_key);
create index ix_fct_lead_campaign on dw.fct_lead (campaign_key);
create index ix_fct_lead_intake on dw.fct_lead (intake_key);
create index ix_fct_lead_created_date on dw.fct_lead (created_date_key);
comment on table dw.fct_lead is
    'Grain: one row per Salesforce lead record (lead_id). is_primary marks the latest record per person.';

-- ---------------------------------------------------------------------------
-- fct_application. Grain: one row per application (application_id).
-- Status is stored lower-case. Per README_data.md, "withdrawn" means admitted and then
-- withdrew, so it counts as admitted. The derived flags are generated columns so the
-- definition lives in one place.
-- ---------------------------------------------------------------------------
create table dw.fct_application (
    application_key     bigint generated always as identity primary key,
    application_id      text not null unique,
    lead_id             text,                        -- degenerate dimension; may be blank or unknown
    has_matching_lead   boolean not null,
    person_key          bigint not null references dw.dim_person (person_key),
    program_key         integer not null references dw.dim_program (program_key),  -- version valid on applied_date
    intake_key          smallint not null references dw.dim_intake (intake_key),
    applied_date_key    integer not null references dw.dim_date (date_key),
    applied_date        date not null,
    decision_date_key   integer references dw.dim_date (date_key),
    decision_date       date,                        -- null while awaiting a decision
    status              text not null
                        check (status in ('applied', 'admitted', 'enrolled', 'rejected', 'withdrawn')),
    is_admitted         boolean generated always as (status in ('admitted', 'enrolled', 'withdrawn')) stored,
    is_enrolled         boolean generated always as (status = 'enrolled') stored,
    _source_row_hash    text not null,
    _run_id             text not null references ops.pipeline_runs (run_id),
    _loaded_at          timestamptz not null default now(),
    check ((decision_date is null) = (decision_date_key is null)),
    check (decision_date is null or decision_date >= applied_date)
);
create index ix_fct_application_person on dw.fct_application (person_key);
create index ix_fct_application_program on dw.fct_application (program_key);
create index ix_fct_application_intake on dw.fct_application (intake_key);
create index ix_fct_application_applied_date on dw.fct_application (applied_date_key);
create index ix_fct_application_decision_date on dw.fct_application (decision_date_key);
comment on table dw.fct_application is 'Grain: one row per application (application_id).';

-- ---------------------------------------------------------------------------
-- fct_payment. Grain: one row per finance transaction line (transaction_id), after
-- removing duplicate transaction IDs. Refunds are separate rows with negative amounts:
-- they reduce collected revenue and are never counted as payments.
-- program_key and intake_key come from the linked application and are null when the
-- payment's application_id is blank or unknown.
-- ---------------------------------------------------------------------------
create table dw.fct_payment (
    payment_key         bigint generated always as identity primary key,
    transaction_id      text not null unique,
    application_id      text,                        -- degenerate dimension
    has_matching_application boolean not null,
    person_key          bigint not null references dw.dim_person (person_key),
    program_key         integer references dw.dim_program (program_key),
    intake_key          smallint references dw.dim_intake (intake_key),
    payment_date_key    integer not null references dw.dim_date (date_key),
    payment_date        date not null,
    payment_type        text not null check (payment_type in ('payment', 'refund')),
    amount_original     numeric(14, 2) not null,
    currency_original   char(3) not null,
    fx_rate_to_kes      numeric(12, 6) not null check (fx_rate_to_kes > 0),
    amount_kes          numeric(14, 2) not null,
    _source_row_hash    text not null,
    _run_id             text not null references ops.pipeline_runs (run_id),
    _loaded_at          timestamptz not null default now(),
    -- A payment is positive and a refund negative, in both currencies.
    check (
        (payment_type = 'payment' and amount_original > 0 and amount_kes > 0)
        or (payment_type = 'refund' and amount_original < 0 and amount_kes < 0)
    )
);
create index ix_fct_payment_person on dw.fct_payment (person_key);
create index ix_fct_payment_program on dw.fct_payment (program_key);
create index ix_fct_payment_intake on dw.fct_payment (intake_key);
create index ix_fct_payment_date on dw.fct_payment (payment_date_key);
comment on table dw.fct_payment is
    'Grain: one row per finance transaction line (transaction_id). Refunds are negative rows.';

-- ---------------------------------------------------------------------------
-- fct_campaign_spend. Grain: one row per campaign per calendar month.
-- A month with no row means no spend was reported; it is not assumed to be zero.
-- ---------------------------------------------------------------------------
create table dw.fct_campaign_spend (
    campaign_spend_key  bigint generated always as identity primary key,
    campaign_key        integer not null references dw.dim_campaign (campaign_key),
    month_start_date_key integer not null references dw.dim_date (date_key),
    month_start         date not null check (extract(day from month_start) = 1),
    spend_original      numeric(14, 2) not null check (spend_original >= 0),
    currency_original   char(3) not null,
    fx_rate_to_kes      numeric(12, 6) not null check (fx_rate_to_kes > 0),
    spend_kes           numeric(14, 2) not null check (spend_kes >= 0),
    _source_row_hash    text not null,
    _run_id             text not null references ops.pipeline_runs (run_id),
    _loaded_at          timestamptz not null default now(),
    unique (campaign_key, month_start)
);
create index ix_fct_campaign_spend_month on dw.fct_campaign_spend (month_start_date_key);
comment on table dw.fct_campaign_spend is 'Grain: one row per campaign per calendar month.';
