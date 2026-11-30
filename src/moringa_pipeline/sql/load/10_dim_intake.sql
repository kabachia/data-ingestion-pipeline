-- dim_intake: one row per intake code, from the intakes reference table.
with desired as (
    select intake_code, to_char(start_date, 'FMMonth YYYY') as intake_name, start_date
    from staging.current_intakes
),
upsert as (
    insert into dw.dim_intake as d (intake_code, intake_name, start_date, _run_id)
    select intake_code, intake_name, start_date, %(run_id)s from desired
    on conflict (intake_code) do update
        set intake_name = excluded.intake_name,
            start_date = excluded.start_date,
            _run_id = excluded._run_id,
            _loaded_at = now()
        where (d.intake_name, d.start_date) is distinct from (excluded.intake_name, excluded.start_date)
    returning (xmax = 0) as inserted
)
select (select count(*) from desired) as rows_in,
       (select count(*) from desired) as rows_matched,
       count(*) filter (where inserted) as inserted,
       count(*) filter (where not inserted) as updated
from upsert;
