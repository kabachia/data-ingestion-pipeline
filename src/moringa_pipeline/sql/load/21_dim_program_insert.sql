-- dim_program, Type 2 SCD, part 2 of 2: insert versions that do not exist yet.
with versions as (
    select program_lineage,
           program_name,
           effective_from as valid_from,
           fee_kes,
           coalesce(
               lead(effective_from) over (partition by program_lineage order by effective_from),
               date '9999-12-31'
           ) as valid_to
    from staging.current_program_fees
),
inserted as (
    insert into dw.dim_program
        (program_lineage, program_name, fee_kes, valid_from, valid_to, is_current, _run_id)
    select program_lineage, program_name, fee_kes, valid_from, valid_to,
           valid_to = date '9999-12-31', %(run_id)s
    from versions
    order by program_lineage, valid_from
    on conflict (program_lineage, valid_from) do nothing
    returning 1
)
select (select count(*) from versions) as rows_in,
       (select count(*) from versions) as rows_matched,
       (select count(*) from inserted) as inserted,
       0 as updated;
