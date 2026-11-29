# data-ingestion-pipeline

Moringa admissions funnel and revenue pipeline: messy source CSVs → raw and staging
layers → a star-schema warehouse in Postgres → a Dash dashboard served from Flask,
orchestrated by Airflow.

> Work in progress. Sections for architecture, data cleaning rules, orchestration,
> release and rollback, and known limitations are added as each part is built.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/moringa_pipeline/` | The pipeline package (config, logging, database, CLI) |
| `conf/pipeline.yaml` | Which source files to load and their keys; business settings |
| `candidate_data/` | Source extracts and reference tables provided for the assessment |
| `tests/` | pytest suite |
| `airflow/` | Airflow DAGs, plugins and config mounted into the Airflow containers |
| `docker/` | Container setup files (Postgres init script) |
| `docker-compose.yml` | Postgres and Airflow for local development |

## Development setup

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env                  # then set AIRFLOW_UID=$(id -u), FERNET_KEY and a JWT secret
uv sync                               # creates .venv with Python 3.12 and all dependencies
docker compose up -d postgres         # starts Postgres with the airflow and warehouse databases
uv run moringa-pipeline check-db      # confirms the pipeline can reach the warehouse
uv run moringa-pipeline migrate       # creates or upgrades the warehouse schema
```

The warehouse schema is a set of numbered SQL migrations in
`src/moringa_pipeline/sql/migrations/`. `migrate` applies the pending ones and records them,
with checksums, in `ops.schema_migrations`. To change the schema, add a new file rather than
editing an applied one. The design is described in [docs/data_model.md](docs/data_model.md).

Configuration lives outside the code: connection details and paths come from environment
variables (or `.env`), and what the pipeline processes comes from `conf/pipeline.yaml`.
`uv run moringa-pipeline show-config` prints the resolved settings with the password masked.

## Tests and linting

```bash
uv run pytest                         # run the test suite
uv run ruff check . && uv run ruff format --check .
```

Integration tests (marked `integration`) use a separate `warehouse_test` database, which the
compose Postgres creates on first start. They wipe and rebuild its schema on each run, and are
skipped if it is unreachable. Run only the fast unit tests with `uv run pytest -m "not integration"`.

CI (`.github/workflows/ci.yml`) runs the same lint and test commands on every push, against a
Postgres service container, and fails instead of skipping if the database is missing.
