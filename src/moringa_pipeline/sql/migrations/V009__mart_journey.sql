-- Business question 4 on the dashboard: how long a person takes from first contact to
-- application to first payment. Same definitions as q4 (sql/queries/q4_time_to_convert.sql),
-- kept per person so the dashboard can filter by intake, program and date and still take
-- exact medians and percentiles (which cannot be pre-aggregated and summed).
--
-- Grain: one row per person who applied. ~300,000 rows at the 1M-lead scale.
create materialized view mart.journey as
with first_lead as (
    select person_key, min(created_date) as first_lead_date
    from dw.fct_lead
    group by person_key
),
first_application as (
    select distinct on (a.person_key) a.person_key, a.applied_date, a.intake_key,
           pr.program_lineage
    from dw.fct_application a
    join dw.dim_program pr using (program_key)
    order by a.person_key, a.applied_date, a.application_id
),
first_payment as (
    select person_key, min(payment_date) as first_payment_date
    from dw.fct_payment
    where payment_type = 'payment'
    group by person_key
)
select a.person_key,
       a.intake_key,
       a.program_lineage,
       a.applied_date,
       a.applied_date - l.first_lead_date as days_lead_to_application,
       p.first_payment_date - a.applied_date as days_application_to_payment,
       p.first_payment_date - l.first_lead_date as days_lead_to_payment
from first_application a
left join first_lead l using (person_key)
left join first_payment p using (person_key);

create unique index ux_mart_journey on mart.journey (person_key);
comment on materialized view mart.journey is
    'Grain: one row per person who applied. Days from first lead to first application to '
    'first payment (see q4); null where the person had no lead or has not paid.';
