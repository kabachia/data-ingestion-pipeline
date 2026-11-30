-- fct_lead: one row per lead record.
--   program_key   version of the program of interest valid on created_date
--   campaign_key  the lead's campaign, or its channel's "(no campaign)" placeholder
--   intake_key    first intake starting at least 14 days after created_date (README_data.md)
--   is_primary    the person's most recently updated lead record
with leads as (
    select l.lead_id,
           p.person_key,
           pr.program_key,
           c.campaign_key,
           (select i.intake_key
              from dw.dim_intake i
             where i.start_date >= l.created_date + 14
             order by i.start_date
             limit 1) as intake_key,
           to_char(l.created_date, 'YYYYMMDD')::integer as created_date_key,
           l.created_date,
           l.updated_at,
           l.lead_source,
           l._row_hash
    from staging.current_leads l
    join tmp_person_identity t using (identity_key)
    join dw.dim_person p on p.identity_key = t.person_identity_key
    join tmp_channels ch on ch.channel = l.channel
    join dw.dim_campaign c on c.campaign_code = coalesce(l.campaign_code, ch.placeholder_code)
    left join dw.dim_program pr
           on pr.program_lineage = l.program_lineage
          and l.created_date >= pr.valid_from and l.created_date < pr.valid_to
),
desired as (
    select *,
           row_number() over (partition by person_key order by updated_at desc, lead_id desc) = 1
               as is_primary
    from leads
),
upsert as (
    insert into dw.fct_lead as f
        (lead_id, person_key, program_key, campaign_key, intake_key, created_date_key,
         created_date, updated_at, lead_source, is_primary, _source_row_hash, _run_id)
    select lead_id, person_key, program_key, campaign_key, intake_key, created_date_key,
           created_date, updated_at, lead_source, is_primary, _row_hash, %(run_id)s
    from desired
    on conflict (lead_id) do update
        set person_key = excluded.person_key,
            program_key = excluded.program_key,
            campaign_key = excluded.campaign_key,
            intake_key = excluded.intake_key,
            created_date_key = excluded.created_date_key,
            created_date = excluded.created_date,
            updated_at = excluded.updated_at,
            lead_source = excluded.lead_source,
            is_primary = excluded.is_primary,
            _source_row_hash = excluded._source_row_hash,
            _run_id = excluded._run_id,
            _loaded_at = now()
        where (f.person_key, f.program_key, f.campaign_key, f.intake_key, f.created_date,
               f.updated_at, f.lead_source, f.is_primary, f._source_row_hash)
              is distinct from
              (excluded.person_key, excluded.program_key, excluded.campaign_key,
               excluded.intake_key, excluded.created_date, excluded.updated_at,
               excluded.lead_source, excluded.is_primary, excluded._source_row_hash)
    returning (xmax = 0) as inserted
)
select (select count(*) from staging.current_leads) as rows_in,
       (select count(*) from desired) as rows_matched,
       count(*) filter (where inserted) as inserted,
       count(*) filter (where not inserted) as updated
from upsert;
