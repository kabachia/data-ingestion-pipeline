-- Raw layer: source files exactly as received. Every source column is text, values are
-- not trimmed or converted, and empty fields stay as empty strings. Nothing here is ever
-- updated; the transform step reads it and writes to staging.

-- Grain: one row per source file landed. A file is identified by the SHA-256 of its
-- contents, so landing the same file twice is detected and skipped.
create table ops.source_files (
    batch_id        bigint generated always as identity primary key,
    source          text not null,               -- leads, applications, ...
    file_name       text not null,
    file_sha256     text not null check (file_sha256 ~ '^[0-9a-f]{64}$'),
    row_count       integer not null default 0 check (row_count >= 0),
    run_id          text not null references ops.pipeline_runs (run_id),
    landed_at       timestamptz not null default now(),
    unique (source, file_sha256)
);
create index ix_source_files_run on ops.source_files (run_id);
comment on table ops.source_files is
    'Grain: one row per source file landed in the raw layer, identified by content hash.';

-- Each raw table: the source columns, then the batch and the record number in the file
-- (data rows start at 2 because the header is record 1).

create table raw.leads (
    lead_id text, email text, phone text, full_name text, program_interest text,
    campaign text, source text, created_date text, updated_at text,
    _batch_id bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    primary key (_batch_id, _source_row_number)
);

create table raw.applications (
    application_id text, lead_id text, email text, program text, intake text,
    status text, applied_date text, decision_date text,
    _batch_id bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    primary key (_batch_id, _source_row_number)
);

create table raw.payments (
    transaction_id text, student_email text, application_id text, amount text,
    currency text, payment_date text, type text,
    _batch_id bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    primary key (_batch_id, _source_row_number)
);

create table raw.campaigns (
    campaign text, channel text, month text, spend text, currency text,
    _batch_id bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    primary key (_batch_id, _source_row_number)
);

create table raw.program_fees (
    program text, effective_from text, fee_kes text,
    _batch_id bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    primary key (_batch_id, _source_row_number)
);

create table raw.intakes (
    intake text, start_date text,
    _batch_id bigint not null references ops.source_files (batch_id) on delete cascade,
    _source_row_number integer not null,
    primary key (_batch_id, _source_row_number)
);

comment on table raw.leads is 'Grain: one row per record in a landed leads file.';
comment on table raw.applications is 'Grain: one row per record in a landed applications file.';
comment on table raw.payments is 'Grain: one row per record in a landed payments file.';
comment on table raw.campaigns is 'Grain: one row per record in a landed campaigns file.';
comment on table raw.program_fees is 'Grain: one row per record in a landed program fees file.';
comment on table raw.intakes is 'Grain: one row per record in a landed intakes file.';
