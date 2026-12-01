-- Database roles for people and services reading the warehouse (docs/governance.md, Q3).
--
-- Run by a database administrator (needs CREATEROLE), after `moringa-pipeline migrate`, and
-- again after any migration that adds tables or views. Safe to rerun.
--
--   psql -U <admin> -d warehouse -f sql/admin/roles.sql
--
-- Roles are groups (NOLOGIN). People and services get their own login role and are made
-- members, e.g.  create role jane login in role bi_finance;
--
--   bi_admissions  funnel, marketing and time-to-convert data. Facts and dimensions, but not
--                  dw.dim_person, and payments without their amounts.
--   bi_finance     everything bi_admissions has, plus payment amounts and the revenue marts.
--   pii_steward    may re-identify a pseudonymised person, through a logged function only.
--
-- Nobody but the pipeline's own role (the owner) reads raw, staging, ops.rejects or
-- dw.dim_person, which hold names, emails and phone numbers.

do $$
begin
    if not exists (select from pg_roles where rolname = 'bi_admissions') then
        create role bi_admissions nologin;
    end if;
    if not exists (select from pg_roles where rolname = 'bi_finance') then
        create role bi_finance nologin in role bi_admissions;
    end if;
    if not exists (select from pg_roles where rolname = 'pii_steward') then
        create role pii_steward nologin;
    end if;
end
$$;

-- Personal data: closed to everyone but the owner.
revoke all on schema raw, staging, private from public;
revoke all on all tables in schema raw, staging, private from public;
revoke all on dw.dim_person, ops.rejects from public, bi_admissions, bi_finance;

-- bi_admissions
grant usage on schema dw, mart, analytics, ops to bi_admissions;
grant select on dw.dim_date, dw.dim_program, dw.dim_campaign, dw.dim_intake,
                dw.fct_lead, dw.fct_application, dw.fct_campaign_spend
    to bi_admissions;
-- Whether and when someone paid (the funnel's last stage), but not how much.
grant select (payment_key, transaction_id, application_id, has_matching_application,
              person_key, program_key, intake_key, payment_date_key, payment_date,
              payment_type)
    on dw.fct_payment to bi_admissions;
grant select on analytics.person to bi_admissions;
grant select on mart.funnel, mart.spend_monthly, mart.lead_cohorts, mart.journey
    to bi_admissions;
grant select on ops.pipeline_runs, ops.dq_results to bi_admissions;  -- data freshness

-- bi_finance: payment amounts and revenue.
grant select on dw.fct_payment to bi_finance;
grant select on mart.revenue, mart.collections_daily to bi_finance;

-- pii_steward: the logged re-identification function, and nothing else in `private`.
grant usage on schema private to pii_steward;
grant execute on function private.reidentify(text, text) to pii_steward;

-- The ops.reidentification_log row is written in the caller's transaction, so a caller who
-- rolls back also removes the row. The record that cannot be undone is the server log:
-- every statement pii_steward members run is logged there (with pgaudit, or Cloud SQL's
-- audit logs, in production). Setting it needs a superuser; skipped otherwise, with a notice.
do $$
begin
    if (select rolsuper from pg_roles where rolname = current_user) then
        alter role pii_steward set log_statement = 'all';
    else
        raise notice 'not a superuser: ask one to run  alter role pii_steward set log_statement = ''all''';
    end if;
end
$$;
