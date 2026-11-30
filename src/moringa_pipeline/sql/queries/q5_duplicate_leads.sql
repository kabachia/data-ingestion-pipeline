-- Q5. Leads that are duplicates by normalised email, keeping the most recently updated record.
--
-- Emails are already normalised in staging (trimmed, lower-cased, "+tag" removed), so
-- "ROSE@X.example" and "rose+promo@x.example" are the same address. Within each email, a
-- window function ranks the records by updated_at, newest first; rank 1 is kept. Ties on
-- updated_at fall back to the higher lead_id, so the result is always the same.
-- The warehouse stores the same choice as dw.fct_lead.is_primary. (Leads with no email are
-- matched on phone there; they are outside this question, which is about email.)
-- Contains contact details: an operational query, not for general analysts.
with ranked as (
    select lead_id,
           email_normalised,
           full_name,
           created_date,
           updated_at,
           row_number() over (partition by email_normalised
                              order by updated_at desc, lead_id desc) as recency_rank,
           count(*) over (partition by email_normalised) as records_for_email
    from staging.current_leads
    where email_normalised is not null
)
select email_normalised,
       lead_id,
       full_name,
       created_date,
       updated_at,
       recency_rank,
       recency_rank = 1 as keep,
       records_for_email
from ranked
where records_for_email > 1
order by email_normalised, recency_rank;
