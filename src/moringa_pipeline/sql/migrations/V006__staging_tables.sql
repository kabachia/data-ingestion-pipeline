-- Staging layer: cleaned, typed and normalised rows, still one row per source record.
-- Each row keeps its batch and record number, so it traces back to raw, and _row_hash
-- (a hash of the cleaned business columns) lets the load skip rows that did not change.
-- Rows that fail a cleaning rule are in ops.rejects instead, never in both.

-- Track each landed file through the pipeline: transformed, then loaded.
alter table ops.source_files
    add column transformed_run_id text references ops.pipeline_runs (run_id),
    add column transformed_at timestamptz,
    add column loaded_run_id text references ops.pipeline_runs (run_id),
    add column loaded_at timestamptz;

-- Rejects belong to a batch, so re-transforming a batch replaces its rejects.
alter table ops.rejects
    add column batch_id bigint not null references ops.source_files (batch_id) on delete cascade;
create index ix_rejects_batch on ops.rejects (batch_id);

create table staging.program_fees (
    program_lineage text not null,
    program_name    text not null,
    effective_from  date not null,
    fee_kes         numeric(12, 2) not null,
    _batch_id       bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    _row_hash       text not null,
    _run_id         text not null references ops.pipeline_runs (run_id),
    primary key (_batch_id, _source_row_number)
);

create table staging.intakes (
    intake_code     text not null,
    start_date      date not null,
    _batch_id       bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    _row_hash       text not null,
    _run_id         text not null references ops.pipeline_runs (run_id),
    primary key (_batch_id, _source_row_number)
);

create table staging.leads (
    lead_id         text not null,
    identity_key    text not null,
    email_normalised text,
    phone_e164      text,
    full_name       text,
    program_lineage text,
    lead_source     text not null,   -- channel named by the lead's source field
    campaign_code   text,            -- null when no campaign, or the text was not recognised
    campaign_name   text,
    channel         text not null,   -- campaign's channel if recognised, else lead_source
    campaign_unmatched boolean not null,
    created_date    date not null,
    updated_at      timestamp not null,
    _batch_id       bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    _row_hash       text not null,
    _run_id         text not null references ops.pipeline_runs (run_id),
    primary key (_batch_id, _source_row_number)
);
create index ix_staging_leads_lead_id on staging.leads (lead_id);

create table staging.applications (
    application_id  text not null,
    lead_id         text,
    identity_key    text not null,
    email_normalised text not null,
    program_lineage text not null,
    intake_code     text not null,
    status          text not null,
    applied_date    date not null,
    decision_date   date,
    _batch_id       bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    _row_hash       text not null,
    _run_id         text not null references ops.pipeline_runs (run_id),
    primary key (_batch_id, _source_row_number)
);
create index ix_staging_applications_id on staging.applications (application_id);

create table staging.payments (
    transaction_id  text not null,
    identity_key    text not null,
    email_normalised text not null,
    application_id  text,
    payment_type    text not null,
    amount_original numeric(14, 2) not null,
    currency_original char(3) not null,
    fx_rate_to_kes  numeric(12, 6) not null,
    amount_kes      numeric(14, 2) not null,
    payment_date    date not null,
    _batch_id       bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    _row_hash       text not null,
    _run_id         text not null references ops.pipeline_runs (run_id),
    primary key (_batch_id, _source_row_number)
);
create index ix_staging_payments_transaction on staging.payments (transaction_id);

create table staging.campaigns (
    campaign_code   text not null,
    campaign_name   text not null,
    channel         text not null,
    month_start     date not null,
    spend_original  numeric(14, 2) not null,
    currency_original char(3) not null,
    fx_rate_to_kes  numeric(12, 6) not null,
    spend_kes       numeric(14, 2) not null,
    _batch_id       bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    _row_hash       text not null,
    _run_id         text not null references ops.pipeline_runs (run_id),
    primary key (_batch_id, _source_row_number)
);

comment on table staging.program_fees is 'Grain: one cleaned row per program fees record.';
comment on table staging.intakes is 'Grain: one cleaned row per intakes record.';
comment on table staging.leads is 'Grain: one cleaned row per lead record that passed the rules.';
comment on table staging.applications is 'Grain: one cleaned row per application record that passed the rules.';
comment on table staging.payments is 'Grain: one cleaned row per payment record that passed the rules.';
comment on table staging.campaigns is 'Grain: one cleaned row per campaign-month record that passed the rules.';
