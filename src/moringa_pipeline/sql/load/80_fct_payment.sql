-- fct_payment: one row per transaction.
-- program_key and intake_key come from the linked application, and stay null when the
-- application_id is blank or names no loaded application (the payment is unallocated).
with desired as (
    select pm.transaction_id,
           pm.application_id,
           a.application_id is not null as has_matching_application,
           p.person_key,
           pr.program_key,
           i.intake_key,
           to_char(pm.payment_date, 'YYYYMMDD')::integer as payment_date_key,
           pm.payment_date,
           pm.payment_type,
           pm.amount_original,
           pm.currency_original,
           pm.fx_rate_to_kes,
           pm.amount_kes,
           pm._row_hash
    from staging.current_payments pm
    join tmp_person_identity t using (identity_key)
    join dw.dim_person p on p.identity_key = t.person_identity_key
    left join staging.current_applications a on a.application_id = pm.application_id
    left join dw.dim_intake i on i.intake_code = a.intake_code
    left join dw.dim_program pr
           on pr.program_lineage = a.program_lineage
          and a.applied_date >= pr.valid_from and a.applied_date < pr.valid_to
),
upsert as (
    insert into dw.fct_payment as f
        (transaction_id, application_id, has_matching_application, person_key, program_key,
         intake_key, payment_date_key, payment_date, payment_type, amount_original,
         currency_original, fx_rate_to_kes, amount_kes, _source_row_hash, _run_id)
    select transaction_id, application_id, has_matching_application, person_key, program_key,
           intake_key, payment_date_key, payment_date, payment_type, amount_original,
           currency_original, fx_rate_to_kes, amount_kes, _row_hash, %(run_id)s
    from desired
    on conflict (transaction_id) do update
        set application_id = excluded.application_id,
            has_matching_application = excluded.has_matching_application,
            person_key = excluded.person_key,
            program_key = excluded.program_key,
            intake_key = excluded.intake_key,
            payment_date_key = excluded.payment_date_key,
            payment_date = excluded.payment_date,
            payment_type = excluded.payment_type,
            amount_original = excluded.amount_original,
            currency_original = excluded.currency_original,
            fx_rate_to_kes = excluded.fx_rate_to_kes,
            amount_kes = excluded.amount_kes,
            _source_row_hash = excluded._source_row_hash,
            _run_id = excluded._run_id,
            _loaded_at = now()
        where (f.application_id, f.has_matching_application, f.person_key, f.program_key,
               f.intake_key, f.payment_date, f.payment_type, f.amount_original,
               f.currency_original, f.fx_rate_to_kes, f.amount_kes, f._source_row_hash)
              is distinct from
              (excluded.application_id, excluded.has_matching_application, excluded.person_key,
               excluded.program_key, excluded.intake_key, excluded.payment_date,
               excluded.payment_type, excluded.amount_original, excluded.currency_original,
               excluded.fx_rate_to_kes, excluded.amount_kes, excluded._source_row_hash)
    returning (xmax = 0) as inserted
)
select (select count(*) from staging.current_payments) as rows_in,
       (select count(*) from desired) as rows_matched,
       count(*) filter (where inserted) as inserted,
       count(*) filter (where not inserted) as updated
from upsert;
