-- Conformed dimensions shared by every fact table, plus the FX reference table.
--
-- Conventions: surrogate keys are <name>_key, source identifiers are <name>_id or <name>_code.
-- Lineage columns: _run_id (the pipeline run that last wrote the row) and _loaded_at.

-- ---------------------------------------------------------------------------
-- dim_date. Grain: one row per calendar day. Static, so it is filled here.
-- ---------------------------------------------------------------------------
create table dw.dim_date (
    date_key        integer primary key,         -- yyyymmdd, e.g. 20260511
    calendar_date   date not null unique,
    year            smallint not null,
    quarter         smallint not null check (quarter between 1 and 4),
    month           smallint not null check (month between 1 and 12),
    month_name      text not null,               -- January ...
    year_month      text not null,               -- 2026-05
    month_start     date not null,
    iso_week        smallint not null,
    day_of_week     smallint not null check (day_of_week between 1 and 7),  -- ISO: Monday = 1
    is_weekend      boolean not null
);
comment on table dw.dim_date is 'Grain: one row per calendar day, 2020-01-01 to 2030-12-31.';

insert into dw.dim_date
select
    to_char(d, 'YYYYMMDD')::integer,
    d,
    extract(year from d),
    extract(quarter from d),
    extract(month from d),
    trim(to_char(d, 'Month')),
    to_char(d, 'YYYY-MM'),
    date_trunc('month', d)::date,
    extract(week from d),
    extract(isodow from d),
    extract(isodow from d) in (6, 7)
from generate_series(date '2020-01-01', date '2030-12-31', interval '1 day') as g(d);

create index ix_dim_date_year_month on dw.dim_date (year_month);

-- ---------------------------------------------------------------------------
-- dim_person. Grain: one row per resolved person.
-- A person is identified by normalised email; when a source row has no email, by
-- normalised phone (E.164). identity_key records which one was used.
-- ---------------------------------------------------------------------------
create table dw.dim_person (
    person_key      bigint generated always as identity primary key,
    identity_key    text not null unique,        -- 'email:<email>' or 'phone:<+2547...>'
    identity_type   text not null check (identity_type in ('email', 'phone')),
    email_normalised text,
    phone_e164      text check (phone_e164 ~ '^\+[1-9][0-9]{7,14}$'),
    full_name       text,
    first_seen_date date,
    _run_id         text not null references ops.pipeline_runs (run_id),
    _loaded_at      timestamptz not null default now(),
    check (
        (identity_type = 'email' and email_normalised is not null)
        or (identity_type = 'phone' and phone_e164 is not null)
    )
);
-- Two people can share a phone (e.g. family members), so phone is indexed, not unique.
create unique index ux_dim_person_email on dw.dim_person (email_normalised)
    where email_normalised is not null;
create index ix_dim_person_phone on dw.dim_person (phone_e164);
comment on table dw.dim_person is
    'Grain: one row per person, identified by normalised email, else normalised phone. Contains PII.';

-- ---------------------------------------------------------------------------
-- dim_program. Type 2 slowly changing dimension.
-- Grain: one row per program per name/fee version.
-- A rename (Software Engineering -> Full-Stack Software Engineering on 2026-03-01) closes
-- the old row and opens a new one. program_lineage stays the same across versions, so
-- funnel reports group by lineage while fees use the version valid at the event date.
-- Validity is half-open: valid_from <= date < valid_to.
-- ---------------------------------------------------------------------------
create table dw.dim_program (
    program_key     integer generated always as identity primary key,
    program_lineage text not null,               -- stable code, e.g. software-engineering
    program_name    text not null,               -- display name valid in this period
    fee_kes         numeric(12, 2) not null check (fee_kes >= 0),
    valid_from      date not null,
    valid_to        date not null default date '9999-12-31',
    is_current      boolean not null,
    _run_id         text not null references ops.pipeline_runs (run_id),
    _loaded_at      timestamptz not null default now(),
    check (valid_from < valid_to),
    unique (program_lineage, valid_from),
    -- No two versions of the same program may overlap in time.
    exclude using gist (program_lineage with =, daterange(valid_from, valid_to) with &&)
);
-- At most one current version per program.
create unique index ux_dim_program_current on dw.dim_program (program_lineage) where is_current;
comment on table dw.dim_program is
    'SCD Type 2. Grain: one row per program per name/fee version (valid_from inclusive, valid_to exclusive).';

-- ---------------------------------------------------------------------------
-- dim_intake. Grain: one row per intake (cohort start).
-- ---------------------------------------------------------------------------
create table dw.dim_intake (
    intake_key      smallint generated always as identity primary key,
    intake_code     text not null unique check (intake_code ~ '^[0-9]{4}-[0-9]{2}$'),  -- 2026-05
    intake_name     text not null,               -- May 2026
    start_date      date not null unique,
    _run_id         text not null references ops.pipeline_runs (run_id),
    _loaded_at      timestamptz not null default now()
);
comment on table dw.dim_intake is 'Grain: one row per intake (cohort start date).';

-- ---------------------------------------------------------------------------
-- dim_campaign. Grain: one row per marketing campaign, plus one placeholder row per
-- channel for leads with no campaign recorded (so every lead still has a channel).
-- ---------------------------------------------------------------------------
create table dw.dim_campaign (
    campaign_key    integer generated always as identity primary key,
    campaign_code   text not null unique,        -- normalised, e.g. facebook-software-engineering
    campaign_name   text not null,               -- display name, from campaigns.csv where known
    channel         text not null,               -- Facebook, Google Ads, Organic, Referral, ...
    is_paid         boolean not null,            -- paid channels have spend in fct_campaign_spend
    is_placeholder  boolean not null default false,  -- "(no campaign)" row for a channel
    _run_id         text not null references ops.pipeline_runs (run_id),
    _loaded_at      timestamptz not null default now()
);
create index ix_dim_campaign_channel on dw.dim_campaign (channel);
comment on table dw.dim_campaign is
    'Grain: one row per campaign, plus one "(no campaign)" placeholder per channel.';

-- ---------------------------------------------------------------------------
-- ref.fx_rate. Exchange rates to KES, loaded from conf/fx_rates.csv.
-- Grain: one row per currency per validity start date.
-- ---------------------------------------------------------------------------
create table ref.fx_rate (
    currency        char(3) not null check (currency ~ '^[A-Z]{3}$'),
    valid_from      date not null,
    rate_to_kes     numeric(12, 6) not null check (rate_to_kes > 0),
    rate_source     text not null,
    primary key (currency, valid_from)
);
comment on table ref.fx_rate is
    'Grain: one row per currency per validity start date. Amount in KES = amount x rate_to_kes.';
