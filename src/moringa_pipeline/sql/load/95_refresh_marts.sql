-- Rebuild the dashboard marts from the freshly loaded warehouse, inside the load's
-- transaction: the dashboard sees new facts and new marts at the same moment, never one
-- without the other. CONCURRENTLY lets dashboard queries keep reading the previous version
-- while the refresh runs, instead of waiting on a lock.
refresh materialized view concurrently mart.funnel;
refresh materialized view concurrently mart.spend_monthly;
refresh materialized view concurrently mart.lead_cohorts;
refresh materialized view concurrently mart.revenue;
refresh materialized view concurrently mart.collections_daily;
