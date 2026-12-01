-- Pseudonymised access for analysts (docs/governance.md, question 2).
--
-- Personal data lives only in dw.dim_person, the raw and staging layers and ops.rejects;
-- the fact tables carry a surrogate person_key and nothing else about the person. Analysts
-- read the facts, the marts and the views in the `analytics` schema below, never those
-- tables. Grants are made by sql/admin/roles.sql, which a database administrator runs.
--
-- Technique: keyed hashing (HMAC-SHA256) with a secret key. The same email always gives the
-- same token, so analysts can still count, join and de-duplicate people, but without the key
-- a token cannot be reversed, and cannot be matched by hashing a list of guessed emails (the
-- attack that breaks a plain, unsalted hash of an email or phone number).

create extension if not exists pgcrypto;

create schema if not exists private;
revoke all on schema private from public;

-- The key. One row, generated in the database. In production it would come from a secret
-- manager and be set by the deployment instead; rotating it changes every token.
create table private.pseudonym_key (
    id          boolean primary key default true check (id),
    key         bytea not null default gen_random_bytes(32),
    created_at  timestamptz not null default now()
);
insert into private.pseudonym_key default values;

create schema if not exists analytics;
comment on schema analytics is
    'Analyst-facing views: no names, emails or phone numbers. Personal identifiers appear '
    'only as HMAC-SHA256 tokens.';

-- The key is read by the view itself (with the view owner's rights), not through a function
-- analysts could call: they can call hmac(), but they never hold the key.
create view analytics.person as
select p.person_key,
       encode(hmac(convert_to(p.identity_key, 'UTF8'), k.key, 'sha256'), 'hex') as person_token,
       p.identity_type,
       encode(hmac(convert_to(p.email_normalised, 'UTF8'), k.key, 'sha256'), 'hex') as email_token,
       encode(hmac(convert_to(p.phone_e164, 'UTF8'), k.key, 'sha256'), 'hex') as phone_token,
       p.first_seen_date
from dw.dim_person p
cross join private.pseudonym_key k;
comment on view analytics.person is
    'dim_person without personal data: tokens instead of email and phone, no name.';

-- Re-identification: only for an authorised person (role pii_steward), only with a stated
-- reason, and every call is logged, including who asked.
create table ops.reidentification_log (
    log_id          bigint generated always as identity primary key,
    requested_by    text not null,
    requested_at    timestamptz not null default now(),
    person_token    text not null,
    reason          text not null,
    found           boolean not null
);
comment on table ops.reidentification_log is
    'Every re-identification of a pseudonymised person: who, when, why. Never deleted.';

create function private.reidentify(token text, reason text)
returns table (person_key bigint, email text, phone text, full_name text)
language plpgsql
security definer
set search_path = pg_catalog, pg_temp
as $$
declare
    match dw.dim_person;
begin
    if reason is null or length(trim(reason)) < 10 then
        raise exception 'state the reason for re-identifying this person (at least 10 characters)';
    end if;
    select p.* into match
    from dw.dim_person p cross join private.pseudonym_key k
    where encode(public.hmac(convert_to(p.identity_key, 'UTF8'), k.key, 'sha256'), 'hex') = token;
    insert into ops.reidentification_log (requested_by, person_token, reason, found)
    values (session_user, token, reason, match.person_key is not null);
    if match.person_key is not null then
        return query select match.person_key, match.email_normalised, match.phone_e164,
                            match.full_name;
    end if;
end;
$$;
revoke all on function private.reidentify(text, text) from public;
comment on function private.reidentify(text, text) is
    'Look up the person behind a person_token. Logged in ops.reidentification_log. '
    'Granted to pii_steward only (sql/admin/roles.sql).';
