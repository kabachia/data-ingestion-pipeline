-- dim_person: one row per resolved person (see 40_person_identity.sql).
-- Name and phone come from the person's most recently updated lead. first_seen_date is the
-- earliest date the person appears in any source.
with lead_people as (
    select t.person_identity_key, l.phone_e164, l.full_name, l.created_date, l.updated_at,
           l.lead_id
    from staging.current_leads l
    join tmp_person_identity t using (identity_key)
),
latest_lead as (
    select distinct on (person_identity_key) person_identity_key, phone_e164, full_name
    from lead_people
    order by person_identity_key, updated_at desc, lead_id desc
),
first_seen as (
    select person_identity_key, min(seen) as first_seen_date
    from (
        select person_identity_key, created_date as seen from lead_people
        union all
        select t.person_identity_key, a.applied_date
        from staging.current_applications a join tmp_person_identity t using (identity_key)
        union all
        select t.person_identity_key, p.payment_date
        from staging.current_payments p join tmp_person_identity t using (identity_key)
    ) dates
    group by person_identity_key
),
desired as (
    select f.person_identity_key as identity_key,
           split_part(f.person_identity_key, ':', 1) as identity_type,
           case when f.person_identity_key like 'email:%%'
                then substr(f.person_identity_key, 7) end as email_normalised,
           coalesce(ll.phone_e164,
                    case when f.person_identity_key like 'phone:%%'
                         then substr(f.person_identity_key, 7) end) as phone_e164,
           ll.full_name,
           f.first_seen_date
    from first_seen f
    left join latest_lead ll using (person_identity_key)
),
upsert as (
    insert into dw.dim_person as d
        (identity_key, identity_type, email_normalised, phone_e164, full_name, first_seen_date,
         _run_id)
    select identity_key, identity_type, email_normalised, phone_e164, full_name, first_seen_date,
           %(run_id)s
    from desired
    on conflict (identity_key) do update
        set identity_type = excluded.identity_type,
            email_normalised = excluded.email_normalised,
            phone_e164 = excluded.phone_e164,
            full_name = excluded.full_name,
            first_seen_date = excluded.first_seen_date,
            _run_id = excluded._run_id,
            _loaded_at = now()
        where (d.email_normalised, d.phone_e164, d.full_name, d.first_seen_date)
              is distinct from (excluded.email_normalised, excluded.phone_e164,
                                excluded.full_name, excluded.first_seen_date)
    returning (xmax = 0) as inserted
)
select (select count(distinct person_identity_key) from tmp_person_identity) as rows_in,
       (select count(*) from desired) as rows_matched,
       count(*) filter (where inserted) as inserted,
       count(*) filter (where not inserted) as updated
from upsert;
