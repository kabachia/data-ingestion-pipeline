-- The current version of each source record: when the same key arrives in several files
-- (an incremental extract with changed rows), the row from the latest batch wins, and
-- within a batch the last record in the file. The warehouse load reads these views.

create view staging.current_program_fees as
select distinct on (program_lineage, effective_from) *
from staging.program_fees
order by program_lineage, effective_from, _batch_id desc, _source_row_number desc;

create view staging.current_intakes as
select distinct on (intake_code) *
from staging.intakes
order by intake_code, _batch_id desc, _source_row_number desc;

create view staging.current_leads as
select distinct on (lead_id) *
from staging.leads
order by lead_id, _batch_id desc, _source_row_number desc;

create view staging.current_applications as
select distinct on (application_id) *
from staging.applications
order by application_id, _batch_id desc, _source_row_number desc;

create view staging.current_payments as
select distinct on (transaction_id) *
from staging.payments
order by transaction_id, _batch_id desc, _source_row_number desc;

create view staging.current_campaigns as
select distinct on (campaign_code, month_start) *
from staging.campaigns
order by campaign_code, month_start, _batch_id desc, _source_row_number desc;

-- The DISTINCT ON sorts use these.
create index ix_staging_leads_current on staging.leads (lead_id, _batch_id desc, _source_row_number desc);
create index ix_staging_applications_current
    on staging.applications (application_id, _batch_id desc, _source_row_number desc);
create index ix_staging_payments_current
    on staging.payments (transaction_id, _batch_id desc, _source_row_number desc);
drop index staging.ix_staging_leads_lead_id;
drop index staging.ix_staging_applications_id;
drop index staging.ix_staging_payments_transaction;
