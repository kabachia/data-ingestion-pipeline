-- Q1. Admissions funnel by intake and program: leads, applications, admitted and paid,
-- with the conversion rate at each step. Also one "(all programs)" total row per intake.
--
-- Definitions (the dashboard and docs/user_guide.md use the same ones):
--   leads         people with a lead, counted once (their primary lead record). Intake is the
--                 lead's attributed intake (first intake starting >= 14 days after the lead
--                 was created); program is the program of interest.
--   applications  applications, by the intake and program applied for.
--   admitted      applications admitted: status admitted, enrolled or withdrawn
--                 (withdrawn = admitted, then withdrew).
--   paid          applications with at least one payment. Refunds are not payments.
-- Programs are grouped by lineage, so Software Engineering and its new name, Full-Stack
-- Software Engineering, are one program, shown under its current name.
with program_names as (
    select program_lineage, program_name from dw.dim_program where is_current
),
paid_applications as (
    -- Applications with at least one payment, found in one pass over the payments.
    select distinct application_id
    from dw.fct_payment
    where payment_type = 'payment' and application_id is not null
),
stages as (
    -- One row per lead (person) or application, flagged with the stages it reached.
    select l.intake_key, pr.program_lineage,
           1 as is_lead, 0 as is_application, 0 as is_admitted, 0 as is_paid
    from dw.fct_lead l
    left join dw.dim_program pr using (program_key)
    where l.is_primary
    union all
    select a.intake_key, pr.program_lineage,
           0, 1, a.is_admitted::int, (p.application_id is not null)::int
    from dw.fct_application a
    join dw.dim_program pr using (program_key)
    left join paid_applications p using (application_id)
),
funnel as (
    select intake_key,
           program_lineage,
           grouping(program_lineage) = 1 as is_intake_total,
           sum(is_lead) as leads,
           sum(is_application) as applications,
           sum(is_admitted) as admitted,
           sum(is_paid) as paid
    from stages
    group by grouping sets ((intake_key, program_lineage), (intake_key))
)
select i.intake_code,
       case when f.is_intake_total then '(all programs)'
            else coalesce(n.program_name, '(not stated)') end as program,
       f.leads,
       f.applications,
       f.admitted,
       f.paid,
       round(100.0 * f.applications / nullif(f.leads, 0), 1) as lead_to_application_pct,
       round(100.0 * f.admitted / nullif(f.applications, 0), 1) as application_to_admitted_pct,
       round(100.0 * f.paid / nullif(f.admitted, 0), 1) as admitted_to_paid_pct,
       round(100.0 * f.paid / nullif(f.leads, 0), 1) as lead_to_paid_pct
from funnel f
left join dw.dim_intake i using (intake_key)
left join program_names n using (program_lineage)
order by i.start_date nulls last, f.is_intake_total, program;
