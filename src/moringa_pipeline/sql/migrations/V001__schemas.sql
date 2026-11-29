-- Layers of the warehouse, in the order data flows through them.
create schema if not exists raw;      -- source files loaded as-is (all text), one table per source
create schema if not exists staging;  -- typed, cleaned and normalised rows, still at source grain
create schema if not exists ref;      -- small reference tables maintained in the repo (e.g. FX rates)
create schema if not exists dw;       -- star schema: conformed dimensions and fact tables
create schema if not exists mart;     -- pre-aggregated views for the dashboard
create schema if not exists ops;      -- pipeline runs, metrics, data-quality results, rejects

-- btree_gist lets an exclusion constraint combine "=" on text with "&&" on date ranges,
-- used to stop overlapping validity periods in the program SCD2 dimension.
create extension if not exists btree_gist;
