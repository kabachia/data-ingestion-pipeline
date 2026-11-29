-- Operational tables: every pipeline run, what each step did, data-quality results and
-- quarantined rows. The dashboard reads pipeline_runs to show freshness and run status.

-- Grain: one row per pipeline run.
create table ops.pipeline_runs (
    run_id          text primary key,
    orchestrator_run_id text,                    -- e.g. the Airflow dag_run_id, when run by Airflow
    started_at      timestamptz not null default now(),
    finished_at     timestamptz,
    status          text not null default 'running'
                    check (status in ('running', 'success', 'failed')),
    as_of_date      date not null,               -- the business "today" used by the run
    error_message   text,
    check (finished_at is null or finished_at >= started_at),
    check ((status = 'running') = (finished_at is null))
);
create index ix_pipeline_runs_started_at on ops.pipeline_runs (started_at desc);
comment on table ops.pipeline_runs is 'Grain: one row per pipeline run.';

-- Grain: one row per run, step and source table.
create table ops.step_metrics (
    run_id          text not null references ops.pipeline_runs (run_id) on delete cascade,
    step            text not null,               -- extract, transform, load, ...
    source          text not null,               -- leads, applications, ...
    rows_in         bigint not null check (rows_in >= 0),
    rows_out        bigint not null check (rows_out >= 0),
    rows_rejected   bigint not null default 0 check (rows_rejected >= 0),
    started_at      timestamptz not null,
    finished_at     timestamptz not null,
    primary key (run_id, step, source)
);
comment on table ops.step_metrics is 'Grain: one row per pipeline run, step and source.';

-- Grain: one row per data-quality check per run.
create table ops.dq_results (
    dq_result_id    bigint generated always as identity primary key,
    run_id          text not null references ops.pipeline_runs (run_id) on delete cascade,
    check_name      text not null,
    severity        text not null check (severity in ('critical', 'warning')),
    status          text not null check (status in ('pass', 'fail', 'error')),
    observed_value  numeric,                     -- e.g. number of offending rows
    threshold       numeric,
    details         jsonb,
    checked_at      timestamptz not null default now(),
    unique (run_id, check_name)
);
create index ix_dq_results_failures on ops.dq_results (run_id) where status <> 'pass';
comment on table ops.dq_results is 'Grain: one row per data-quality check per pipeline run.';

-- Grain: one row per source row that failed a cleaning rule. Rows are quarantined here
-- with a reason code instead of being dropped silently.
create table ops.rejects (
    reject_id       bigint generated always as identity primary key,
    run_id          text not null references ops.pipeline_runs (run_id) on delete cascade,
    source          text not null,               -- leads, applications, ...
    source_file     text not null,
    source_row_number integer not null,          -- line in the file, header = line 1
    reason_code     text not null,               -- e.g. INVALID_DATE, UNKNOWN_PROGRAM
    reason_detail   text,
    raw_record      jsonb not null,              -- the row exactly as it arrived
    rejected_at     timestamptz not null default now()
);
create index ix_rejects_source_reason on ops.rejects (source, reason_code);
create index ix_rejects_run on ops.rejects (run_id);
comment on table ops.rejects is
    'Grain: one row per source row that failed a cleaning rule, with a reason code.';
