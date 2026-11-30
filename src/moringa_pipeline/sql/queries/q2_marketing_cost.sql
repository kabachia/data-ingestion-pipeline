-- Q2. Cost per lead and cost per enrolled student, by paid channel and month, with a
-- 3-month rolling figure.
--
-- Definitions:
--   spend_kes        campaign spend reported for the month, in KES. A month with no spend row
--                    for a campaign is unknown, not zero: spend_complete is false when any of
--                    the channel's campaigns did not report that month, and the cost is then
--                    understated.
--   leads            people whose (primary) lead was created that month on that channel.
--   enrolled         of those people, the ones whose application is enrolled. Enrolments are
--                    credited to the month the lead was created (a cohort view), so spend and
--                    the students it brought in sit in the same row.
--   cost_per_*_3m    the current and two previous months together: 3-month spend divided by
--                    3-month leads (or enrolled). This weights each month by its volume, unlike
--                    an average of three monthly ratios. Months with no spend reported are left
--                    out of both sides.
with months as (
    select distinct month_start from dw.fct_campaign_spend
),
channel_campaigns as (
    -- Campaigns that report spend at all, per channel: the number expected each month.
    select c.channel, count(distinct s.campaign_key) as campaigns
    from dw.fct_campaign_spend s
    join dw.dim_campaign c using (campaign_key)
    group by c.channel
),
spend as (
    select c.channel, s.month_start, sum(s.spend_kes) as spend_kes,
           count(*) as campaigns_reported
    from dw.fct_campaign_spend s
    join dw.dim_campaign c using (campaign_key)
    group by c.channel, s.month_start
),
leads as (
    select c.channel,
           date_trunc('month', l.created_date)::date as month_start,
           count(*) as leads,
           count(e.person_key) as enrolled
    from dw.fct_lead l
    join dw.dim_campaign c using (campaign_key)
    left join (select distinct person_key from dw.fct_application where is_enrolled) e
           using (person_key)
    where l.is_primary and c.is_paid
    group by c.channel, date_trunc('month', l.created_date)
),
monthly as (
    -- Every paid channel for every reporting month, so gaps stay visible.
    select cc.channel,
           m.month_start,
           s.spend_kes,
           coalesce(s.campaigns_reported, 0) = cc.campaigns as spend_complete,
           coalesce(l.leads, 0) as leads,
           coalesce(l.enrolled, 0) as enrolled
    from channel_campaigns cc
    cross join months m
    left join spend s on s.channel = cc.channel and s.month_start = m.month_start
    left join leads l on l.channel = cc.channel and l.month_start = m.month_start
)
select channel,
       to_char(month_start, 'YYYY-MM') as month,
       spend_kes,
       spend_complete,
       leads,
       enrolled,
       round(spend_kes / nullif(leads, 0), 2) as cost_per_lead_kes,
       round(spend_kes / nullif(enrolled, 0), 2) as cost_per_enrolled_kes,
       round(sum(spend_kes) over w
             / nullif(sum(leads) filter (where spend_kes is not null) over w, 0), 2)
           as cost_per_lead_3m_kes,
       round(sum(spend_kes) over w
             / nullif(sum(enrolled) filter (where spend_kes is not null) over w, 0), 2)
           as cost_per_enrolled_3m_kes
from monthly
window w as (partition by channel order by month_start
             range between interval '2 months' preceding and current row)
order by channel, month_start;
