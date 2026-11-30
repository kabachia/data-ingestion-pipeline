-- q1 (funnel by intake and program) answered from mart.funnel instead of the fact tables.
-- Same output as src/moringa_pipeline/sql/queries/q1_funnel.sql; this is the query shape the
-- dashboard's data-access layer runs, with filters added to the WHERE clause.
with program_names as (
    select program_lineage, program_name from dw.dim_program where is_current
),
funnel as (
    select intake_key,
           program_lineage,
           grouping(program_lineage) = 1 as is_intake_total,
           sum(leads) as leads,
           sum(applications) as applications,
           sum(admitted) as admitted,
           sum(paid) as paid
    from mart.funnel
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
order by i.start_date nulls last, f.is_intake_total, program
