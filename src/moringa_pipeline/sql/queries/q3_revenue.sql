-- Q3. Collected revenue against expected fees, per intake, in KES, net of refunds.
--
-- Definitions:
--   expected_fees_kes    the fee of every enrolled application: the program version's fee on
--                        the application date (Software Engineering 200,000 before the
--                        2026-03-01 rename, Full-Stack 210,000 after).
--   collected_enrolled_kes  payments minus refunds from enrolled students. This is the
--                        figure to compare with expected fees.
--   outstanding_kes      for each enrolled application, fee minus net collected, never below
--                        zero. A balance of up to KES 5 counts as paid in full: it is rounding
--                        from converting USD payments at a fixed rate.
--   collection_rate_pct  share of enrolled students' fees already collected.
--   retained_withdrawn_kes  what students who withdrew paid, less their refunds: revenue kept,
--                        but not part of expected fees.
--   collected_total_kes  all payments minus all refunds for the intake (enrolled + withdrawn),
--                        the figure that matches Finance's collections.
--   refunds_kes          refunds, as a positive number.
--   admitted_unpaid_fees_kes  fees of applications admitted but not yet paid: potential
--                        revenue, not yet expected.
-- Payments with no known application cannot be given an intake and are shown on a separate
-- "(unallocated)" row, so the grand total still matches Finance.
with applications as (
    select a.application_id, a.intake_key, a.status, pr.fee_kes
    from dw.fct_application a
    join dw.dim_program pr using (program_key)
),
payments as (
    select application_id,
           sum(amount_kes) as net_kes,
           coalesce(-sum(amount_kes) filter (where payment_type = 'refund'), 0) as refunds_kes
    from dw.fct_payment
    where has_matching_application
    group by application_id
),
per_application as (
    select a.intake_key,
           a.status,
           a.fee_kes,
           coalesce(p.net_kes, 0) as net_kes,
           coalesce(p.refunds_kes, 0) as refunds_kes,
           case when a.status = 'enrolled' and a.fee_kes - coalesce(p.net_kes, 0) > 5
                then a.fee_kes - coalesce(p.net_kes, 0) else 0 end as outstanding_kes
    from applications a
    left join payments p using (application_id)
),
by_intake as (
    select intake_key,
           count(*) filter (where status = 'enrolled') as enrolled,
           coalesce(sum(fee_kes) filter (where status = 'enrolled'), 0) as expected_fees_kes,
           coalesce(sum(net_kes) filter (where status = 'enrolled'), 0) as collected_enrolled_kes,
           coalesce(sum(net_kes) filter (where status = 'withdrawn'), 0) as retained_withdrawn_kes,
           sum(net_kes) as collected_total_kes,
           sum(refunds_kes) as refunds_kes,
           sum(outstanding_kes) as outstanding_kes,
           coalesce(sum(fee_kes) filter (where status = 'admitted'), 0) as admitted_unpaid_fees_kes
    from per_application
    group by intake_key
),
unallocated as (
    select count(*) as payments, sum(amount_kes) as collected_total_kes,
           coalesce(-sum(amount_kes) filter (where payment_type = 'refund'), 0) as refunds_kes
    from dw.fct_payment
    where intake_key is null
),
results as (
    select i.intake_code,
           b.enrolled,
           b.expected_fees_kes,
           b.collected_enrolled_kes,
           b.outstanding_kes,
           round(100.0 * (b.expected_fees_kes - b.outstanding_kes)
                 / nullif(b.expected_fees_kes, 0), 1) as collection_rate_pct,
           b.retained_withdrawn_kes,
           b.collected_total_kes,
           b.refunds_kes,
           b.admitted_unpaid_fees_kes,
           sum(b.collected_total_kes) over (order by i.start_date) as collected_cumulative_kes
    from by_intake b
    join dw.dim_intake i using (intake_key)
    union all
    select '(unallocated)', null, null, null, null, null, null, u.collected_total_kes,
           u.refunds_kes, null, null
    from unallocated u
    where u.payments > 0
)
select *
from results
order by intake_code = '(unallocated)', intake_code;
