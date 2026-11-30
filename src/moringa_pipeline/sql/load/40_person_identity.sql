-- Resolve every identity seen in staging to the person it belongs to.
--
-- A person is identified by normalised email, then by normalised phone as a fallback. Most
-- identities are emails and stand for themselves. A phone identity (a lead with no email)
-- is linked to an email person when exactly one email person's leads use that phone;
-- otherwise the phone is a person of its own. The result lives for this transaction only.
create temp table tmp_person_identity on commit drop as
with identities as (
    select identity_key from staging.current_leads
    union
    select identity_key from staging.current_applications
    union
    select identity_key from staging.current_payments
),
phone_owner as (
    select phone_e164, min(identity_key) as identity_key
    from staging.current_leads
    where identity_key like 'email:%' and phone_e164 is not null
    group by phone_e164
    having count(distinct identity_key) = 1
)
select i.identity_key,
       coalesce(o.identity_key, i.identity_key) as person_identity_key
from identities i
left join phone_owner o
       on i.identity_key like 'phone:%'
      and o.phone_e164 = substr(i.identity_key, 7);

create unique index on tmp_person_identity (identity_key);
analyze tmp_person_identity;
