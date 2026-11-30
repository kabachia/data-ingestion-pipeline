-- dim_campaign: paid campaigns from the spend sheet, any further campaigns named on leads,
-- and one "(no campaign)" placeholder per channel. tmp_channels (channel, is_paid,
-- placeholder_code) is filled from conf/mappings.yaml by the load step.
with candidates as (
    select campaign_code, campaign_name, channel, false as is_placeholder, 1 as priority
    from staging.current_campaigns
    union all
    select campaign_code, campaign_name, channel, false, 2
    from staging.current_leads
    where campaign_code is not null
    union all
    select placeholder_code, '(no campaign) - ' || channel, channel, true, 3
    from tmp_channels
),
desired as (
    -- The spend sheet's spelling wins over Salesforce's when both name a campaign.
    select distinct on (c.campaign_code)
           c.campaign_code, c.campaign_name, c.channel, ch.is_paid, c.is_placeholder
    from candidates c
    join tmp_channels ch on ch.channel = c.channel
    order by c.campaign_code, c.priority
),
upsert as (
    insert into dw.dim_campaign as d
        (campaign_code, campaign_name, channel, is_paid, is_placeholder, _run_id)
    select campaign_code, campaign_name, channel, is_paid, is_placeholder, %(run_id)s
    from desired
    on conflict (campaign_code) do update
        set campaign_name = excluded.campaign_name,
            channel = excluded.channel,
            is_paid = excluded.is_paid,
            is_placeholder = excluded.is_placeholder,
            _run_id = excluded._run_id,
            _loaded_at = now()
        where (d.campaign_name, d.channel, d.is_paid, d.is_placeholder)
              is distinct from (excluded.campaign_name, excluded.channel, excluded.is_paid,
                                excluded.is_placeholder)
    returning (xmax = 0) as inserted
)
select (select count(distinct campaign_code) from candidates) as rows_in,
       (select count(*) from desired) as rows_matched,
       count(*) filter (where inserted) as inserted,
       count(*) filter (where not inserted) as updated
from upsert;
