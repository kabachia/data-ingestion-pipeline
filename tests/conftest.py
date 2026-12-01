"""Shared fixtures.

Integration tests run against a separate database, ``<WAREHOUSE_DB>_test`` by default (set
WAREHOUSE_TEST_DB to override). The schema is dropped and rebuilt once per test session.
If that database is unreachable the integration tests are skipped, unless
REQUIRE_DB_TESTS=1 (set in CI), in which case they fail.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from moringa_pipeline.migrations import migrate
from moringa_pipeline.settings import Settings

PIPELINE_SCHEMAS = ["analytics", "private", "mart", "dw", "ref", "staging", "raw", "ops"]


@pytest.fixture(scope="session")
def test_engine():
    settings = Settings()
    db_name = os.environ.get("WAREHOUSE_TEST_DB", f"{settings.warehouse_db}_test")
    if not db_name.endswith("_test"):
        raise RuntimeError(f"refusing to wipe {db_name!r}: test database names must end in _test")

    engine = create_engine(settings.warehouse_url().set(database=db_name))
    try:
        with engine.connect():
            pass
    except OperationalError as exc:
        if os.environ.get("REQUIRE_DB_TESTS") == "1":
            raise
        pytest.skip(f"test database {db_name!r} not reachable: {exc.orig}")

    with engine.begin() as conn:
        for schema in PIPELINE_SCHEMAS:
            conn.execute(text(f'drop schema if exists "{schema}" cascade'))
    migrate(engine)
    yield engine
    engine.dispose()


def reset_data(engine) -> None:
    """Empty every table the pipeline writes; keep the schema and dim_date.

    Every table with pipeline data references ops.pipeline_runs (directly or through
    ops.source_files), so truncating it with CASCADE clears them all.
    """
    with engine.begin() as conn:
        conn.execute(text("truncate ops.pipeline_runs, ref.fx_rate cascade"))


@pytest.fixture
def clean_engine(test_engine):
    """The test database with no data left over from earlier tests."""
    reset_data(test_engine)
    return test_engine


@pytest.fixture
def db(clean_engine):
    """A connection whose changes are rolled back after the test."""
    with clean_engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(
            text(
                "insert into ops.pipeline_runs (run_id, as_of_date) "
                "values ('test-run', '2026-11-20')"
            )
        )
        yield conn
        transaction.rollback()
