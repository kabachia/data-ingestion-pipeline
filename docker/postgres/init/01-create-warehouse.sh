#!/bin/bash
# Runs once, when the Postgres data volume is first created.
# Creates a separate role and database for pipeline output, apart from Airflow's metadata DB,
# plus <warehouse>_test, which the integration tests wipe and rebuild on every run.
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v wh_user="$WAREHOUSE_USER" -v wh_pass="$WAREHOUSE_PASSWORD" \
  -v wh_db="$WAREHOUSE_DB" -v wh_test_db="${WAREHOUSE_DB}_test" <<-'EOSQL'
	CREATE ROLE :"wh_user" WITH LOGIN PASSWORD :'wh_pass';
	CREATE DATABASE :"wh_db" OWNER :"wh_user";
	CREATE DATABASE :"wh_test_db" OWNER :"wh_user";
EOSQL
