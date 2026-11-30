-- dim_program, Type 2 SCD, part 1 of 2: bring existing versions up to date.
--
-- Each program_fees row starts a version of its program lineage. A version is valid from its
-- effective_from until the next version's effective_from (exclusive); the last version is
-- open-ended (9999-12-31) and current. When a rename arrives, this statement closes the old
-- version (sets valid_to) before part 2 inserts the new one, so versions never overlap.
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
desired as (
    select *, valid_to = date '9999-12-31' as is_current from versions
),
changed as (
    update dw.dim_program as d
    set program_name = s.program_name,
        fee_kes = s.fee_kes,
        valid_to = s.valid_to,
        is_current = s.is_current,
        _run_id = %(run_id)s,
        _loaded_at = now()
    from desired as s
    where d.program_lineage = s.program_lineage
      and d.valid_from = s.valid_from
      and (d.program_name, d.fee_kes, d.valid_to, d.is_current)
          is distinct from (s.program_name, s.fee_kes, s.valid_to, s.is_current)
    returning 1
)
select (select count(*) from desired) as rows_in,
       (select count(*) from desired) as rows_matched,
       0 as inserted,
       (select count(*) from changed) as updated;
