-- fct_application: one row per application.
--   program_key        version of the program valid on applied_date
--   has_matching_lead  lead_id names a lead in the lead extract
with desired as (
    select a.application_id,
           a.lead_id,
           exists (select 1 from staging.current_leads l where l.lead_id = a.lead_id)
               as has_matching_lead,
           p.person_key,
           pr.program_key,
           i.intake_key,
           to_char(a.applied_date, 'YYYYMMDD')::integer as applied_date_key,
           a.applied_date,
           to_char(a.decision_date, 'YYYYMMDD')::integer as decision_date_key,
           a.decision_date,
           a.status,
           a._row_hash
    from staging.current_applications a
    join tmp_person_identity t using (identity_key)
    join dw.dim_person p on p.identity_key = t.person_identity_key
    join dw.dim_intake i on i.intake_code = a.intake_code
    join dw.dim_program pr
      on pr.program_lineage = a.program_lineage
     and a.applied_date >= pr.valid_from and a.applied_date < pr.valid_to
),
upsert as (
    insert into dw.fct_application as f
        (application_id, lead_id, has_matching_lead, person_key, program_key, intake_key,
         applied_date_key, applied_date, decision_date_key, decision_date, status,
         _source_row_hash, _run_id)
    select application_id, lead_id, has_matching_lead, person_key, program_key, intake_key,
           applied_date_key, applied_date, decision_date_key, decision_date, status,
           _row_hash, %(run_id)s
    from desired
    on conflict (application_id) do update
        set lead_id = excluded.lead_id,
            has_matching_lead = excluded.has_matching_lead,
            person_key = excluded.person_key,
            program_key = excluded.program_key,
            intake_key = excluded.intake_key,
            applied_date_key = excluded.applied_date_key,
            applied_date = excluded.applied_date,
            decision_date_key = excluded.decision_date_key,
            decision_date = excluded.decision_date,
            status = excluded.status,
            _source_row_hash = excluded._source_row_hash,
            _run_id = excluded._run_id,
            _loaded_at = now()
        where (f.lead_id, f.has_matching_lead, f.person_key, f.program_key, f.intake_key,
               f.applied_date, f.decision_date, f.status, f._source_row_hash)
              is distinct from
              (excluded.lead_id, excluded.has_matching_lead, excluded.person_key,
               excluded.program_key, excluded.intake_key, excluded.applied_date,
               excluded.decision_date, excluded.status, excluded._source_row_hash)
    returning (xmax = 0) as inserted
)
select (select count(*) from staging.current_applications) as rows_in,
       (select count(*) from desired) as rows_matched,
       count(*) filter (where inserted) as inserted,
       count(*) filter (where not inserted) as updated
from upsert;
