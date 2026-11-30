-- Q4. How long people take from first contact to application to first payment:
-- median and 90th percentile, in days, by program.
--
-- For each person who applied:
--   first_lead_date     their earliest lead record (any of their duplicates)
--   applied_date        their first application (each person has one in this data)
--   first_payment_date  their first payment; refunds are not payments
-- People without a lead (they applied directly) are left out of the lead-based intervals,
-- and people who have not paid out of the payment-based ones; the *_people columns say how
-- many each figure is based on. Program is the program applied for, by lineage.
with first_lead as (
    select person_key, min(created_date) as first_lead_date
    from dw.fct_lead
    group by person_key
),
first_application as (
    select distinct on (a.person_key) a.person_key, a.applied_date, pr.program_lineage
    from dw.fct_application a
    join dw.dim_program pr using (program_key)
    order by a.person_key, a.applied_date, a.application_id
),
first_payment as (
    select person_key, min(payment_date) as first_payment_date
    from dw.fct_payment
    where payment_type = 'payment'
    group by person_key
),
journey as (
    -- One row per person: the per-person answer to the question.
    select a.person_key,
           a.program_lineage,
           l.first_lead_date,
           a.applied_date,
           p.first_payment_date,
           a.applied_date - l.first_lead_date as days_lead_to_application,
           p.first_payment_date - a.applied_date as days_application_to_payment,
           p.first_payment_date - l.first_lead_date as days_lead_to_payment
    from first_application a
    left join first_lead l using (person_key)
    left join first_payment p using (person_key)
)
select n.program_name as program,
       count(*) as applicants,
       count(days_lead_to_application) as lead_to_application_people,
       round(percentile_cont(0.5) within group (order by days_lead_to_application)::numeric, 1)
           as lead_to_application_median_days,
       round(percentile_cont(0.9) within group (order by days_lead_to_application)::numeric, 1)
           as lead_to_application_p90_days,
       count(days_application_to_payment) as application_to_payment_people,
       round(percentile_cont(0.5) within group (order by days_application_to_payment)::numeric, 1)
           as application_to_payment_median_days,
       round(percentile_cont(0.9) within group (order by days_application_to_payment)::numeric, 1)
           as application_to_payment_p90_days,
       count(days_lead_to_payment) as lead_to_payment_people,
       round(percentile_cont(0.5) within group (order by days_lead_to_payment)::numeric, 1)
           as lead_to_payment_median_days,
       round(percentile_cont(0.9) within group (order by days_lead_to_payment)::numeric, 1)
           as lead_to_payment_p90_days
from journey j
join dw.dim_program n on n.program_lineage = j.program_lineage and n.is_current
group by n.program_name
order by n.program_name;
