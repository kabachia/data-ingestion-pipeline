-- fct_campaign_spend: one row per campaign per month with reported spend.
with desired as (
    select c.campaign_key,
           to_char(s.month_start, 'YYYYMMDD')::integer as month_start_date_key,
           s.month_start,
           s.spend_original,
           s.currency_original,
           s.fx_rate_to_kes,
           s.spend_kes,
           s._row_hash
    from staging.current_campaigns s
    join dw.dim_campaign c on c.campaign_code = s.campaign_code
),
upsert as (
    insert into dw.fct_campaign_spend as f
        (campaign_key, month_start_date_key, month_start, spend_original, currency_original,
         fx_rate_to_kes, spend_kes, _source_row_hash, _run_id)
    select campaign_key, month_start_date_key, month_start, spend_original, currency_original,
           fx_rate_to_kes, spend_kes, _row_hash, %(run_id)s
    from desired
    on conflict (campaign_key, month_start) do update
        set spend_original = excluded.spend_original,
            currency_original = excluded.currency_original,
            fx_rate_to_kes = excluded.fx_rate_to_kes,
            spend_kes = excluded.spend_kes,
            _source_row_hash = excluded._source_row_hash,
            _run_id = excluded._run_id,
            _loaded_at = now()
        where (f.spend_original, f.currency_original, f.fx_rate_to_kes, f.spend_kes,
               f._source_row_hash)
              is distinct from
              (excluded.spend_original, excluded.currency_original, excluded.fx_rate_to_kes,
               excluded.spend_kes, excluded._source_row_hash)
    returning (xmax = 0) as inserted
)
select (select count(*) from staging.current_campaigns) as rows_in,
       (select count(*) from desired) as rows_matched,
       count(*) filter (where inserted) as inserted,
       count(*) filter (where not inserted) as updated
from upsert;
