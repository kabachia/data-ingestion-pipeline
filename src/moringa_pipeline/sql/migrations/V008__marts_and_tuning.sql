-- Performance: one index for the funnel query, and pre-aggregated marts for the dashboard.
-- docs/performance.md has the query plans and the reasoning.

-- "Did this application receive a payment?" is asked for every application by the funnel
-- (q1) and the revenue figures. Without an index each question scans fct_payment. Partial:
-- refunds are never what is looked up, so they are left out of the index.
create index ix_fct_payment_application_paid
    on dw.fct_payment (application_id)
    where payment_type = 'payment';

-- ---------------------------------------------------------------------------------------
-- Marts: materialised views refreshed at the end of every load, in the same transaction, so
-- the dashboard never sees marts that disagree with the warehouse. Each is aggregated to the
-- grain the dashboard filters on (intake, program, channel, date) and is a small fraction
-- of the fact rows. Each has a unique index, which REFRESH ... CONCURRENTLY needs so that
-- the dashboard can keep reading while a refresh runs.
-- ---------------------------------------------------------------------------------------

-- Grain: intake x program lineage x channel x stage date. Lead rows use the lead's attributed
-- intake and created date; application rows use the application's intake and applied date,
-- and the channel of the person's primary lead ('(no lead)' if they applied directly).
create materialized view mart.funnel as
with person_channel as (
    select l.person_key, c.channel
    from dw.fct_lead l
    join dw.dim_campaign c using (campaign_key)
    where l.is_primary
),
paid_applications as (
    select distinct application_id
    from dw.fct_payment
    where payment_type = 'payment' and application_id is not null
),
stages as (
    select l.intake_key, pr.program_lineage, c.channel, l.created_date as stage_date,
           1 as leads, 0 as applications, 0 as admitted, 0 as paid
    from dw.fct_lead l
    join dw.dim_campaign c using (campaign_key)
    left join dw.dim_program pr using (program_key)
    where l.is_primary
    union all
    select a.intake_key, pr.program_lineage, coalesce(pc.channel, '(no lead)'), a.applied_date,
           0, 1, a.is_admitted::int, (p.application_id is not null)::int
    from dw.fct_application a
    join dw.dim_program pr using (program_key)
    left join person_channel pc using (person_key)
    left join paid_applications p using (application_id)
)
select intake_key, program_lineage, channel, stage_date,
       sum(leads)::int as leads,
       sum(applications)::int as applications,
       sum(admitted)::int as admitted,
       sum(paid)::int as paid
from stages
group by intake_key, program_lineage, channel, stage_date;

create unique index ux_mart_funnel
    on mart.funnel (intake_key, program_lineage, channel, stage_date) nulls not distinct;
comment on materialized view mart.funnel is
    'Grain: intake x program lineage x channel x stage date. Funnel stage counts (see q1).';

-- Grain: paid channel x month. Spend, and whether every campaign of the channel reported.
create materialized view mart.spend_monthly as
with channel_campaigns as (
    select c.channel, count(distinct s.campaign_key) as campaigns_expected
    from dw.fct_campaign_spend s
    join dw.dim_campaign c using (campaign_key)
    group by c.channel
)
select c.channel, s.month_start,
       sum(s.spend_kes) as spend_kes,
       count(*)::int as campaigns_reported,
       cc.campaigns_expected::int as campaigns_expected
from dw.fct_campaign_spend s
join dw.dim_campaign c using (campaign_key)
join channel_campaigns cc using (channel)
group by c.channel, s.month_start, cc.campaigns_expected;

create unique index ux_mart_spend_monthly on mart.spend_monthly (channel, month_start);
comment on materialized view mart.spend_monthly is
    'Grain: channel x month. Campaign spend in KES; months a campaign did not report are absent.';

-- Grain: channel x lead month x intake x program lineage. Leads (people) and how many of them
-- enrolled, credited to the month the lead was created (see q2).
create materialized view mart.lead_cohorts as
select c.channel,
       date_trunc('month', l.created_date)::date as month_start,
       l.intake_key,
       pr.program_lineage,
       count(*)::int as leads,
       count(e.person_key)::int as enrolled
from dw.fct_lead l
join dw.dim_campaign c using (campaign_key)
left join dw.dim_program pr using (program_key)
left join (select distinct person_key from dw.fct_application where is_enrolled) e
       using (person_key)
where l.is_primary
group by c.channel, date_trunc('month', l.created_date), l.intake_key, pr.program_lineage;

create unique index ux_mart_lead_cohorts
    on mart.lead_cohorts (channel, month_start, intake_key, program_lineage) nulls not distinct;
comment on materialized view mart.lead_cohorts is
    'Grain: channel x lead month x intake x program lineage. Leads and enrolled students.';

-- Grain: intake x program lineage x status x applied date. Fees, collections and balances per
-- group of applications, with the same definitions as q3.
create materialized view mart.revenue as
with payments as (
    select application_id,
           sum(amount_kes) as net_kes,
           coalesce(-sum(amount_kes) filter (where payment_type = 'refund'), 0) as refunds_kes
    from dw.fct_payment
    where has_matching_application
    group by application_id
)
select a.intake_key,
       pr.program_lineage,
       a.status,
       a.applied_date,
       count(*)::int as applications,
       sum(pr.fee_kes) as fees_kes,
       sum(coalesce(p.net_kes, 0)) as net_kes,
       sum(coalesce(p.refunds_kes, 0)) as refunds_kes,
       sum(case when a.status = 'enrolled' and pr.fee_kes - coalesce(p.net_kes, 0) > 5
                then pr.fee_kes - coalesce(p.net_kes, 0) else 0 end) as outstanding_kes
from dw.fct_application a
join dw.dim_program pr using (program_key)
left join payments p using (application_id)
group by a.intake_key, pr.program_lineage, a.status, a.applied_date;

create unique index ux_mart_revenue
    on mart.revenue (intake_key, program_lineage, status, applied_date);
comment on materialized view mart.revenue is
    'Grain: intake x program lineage x status x applied date. Fees, net collected, refunds, outstanding (KES).';

-- Grain: intake x program lineage x payment date x payment type. Money in and out by day;
-- intake and program are null for payments with no known application (unallocated).
create materialized view mart.collections_daily as
select p.intake_key,
       pr.program_lineage,
       p.payment_date,
       p.payment_type,
       count(*)::int as transactions,
       sum(p.amount_kes) as amount_kes
from dw.fct_payment p
left join dw.dim_program pr using (program_key)
group by p.intake_key, pr.program_lineage, p.payment_date, p.payment_type;

create unique index ux_mart_collections_daily
    on mart.collections_daily (intake_key, program_lineage, payment_date, payment_type)
    nulls not distinct;
comment on materialized view mart.collections_daily is
    'Grain: intake x program lineage x payment date x payment type. Payments and refunds in KES.';
