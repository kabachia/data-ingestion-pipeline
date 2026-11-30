"""The commands the Airflow DAG calls: one run shared by several step commands.

Covers what the DAG relies on: start-run can be retried, a failed step leaves the run open
for its retry and does not alert, and finish-run --status failed alerts exactly once with
the step's error.
"""

from datetime import date
from pathlib import Path

import pytest
from tests.integration.test_pipeline import FIXTURE, rows
from tests.test_quality import webhook  # noqa: F401  (fixture)

from moringa_pipeline import cli
from moringa_pipeline.settings import get_settings, load_pipeline_config

pytestmark = pytest.mark.integration

RUN = "scheduled__2026-11-30T03:00:00+00:00"  # an Airflow run ID, with its ':' and '+'


@pytest.fixture
def env(clean_engine, monkeypatch, webhook):  # noqa: F811
    url, received = webhook
    monkeypatch.setenv("WAREHOUSE_DB", clean_engine.url.database)
    monkeypatch.setenv("DATA_DIR", str(FIXTURE))
    monkeypatch.setenv("SLACK_WEBHOOK_URL", url)
    get_settings.cache_clear()
    yield clean_engine, received
    get_settings.cache_clear()


def status(engine):
    return rows(
        engine, "select status, error_message from ops.pipeline_runs where run_id = :r", r=RUN
    )


def test_steps_share_one_run_and_finish_cleanly(env):
    engine, received = env

    assert cli.main(["start-run", "--run-id", RUN]) == 0
    assert cli.main(["start-run", "--run-id", RUN]) == 0  # a retried start task is harmless
    for step in ("extract", "transform", "load"):
        assert cli.main([step, "--run-id", RUN]) == 0
    assert cli.main(["finish-run", "--run-id", RUN, "--status", "success"]) == 0

    assert status(engine) == [("success", None)]
    assert rows(
        engine, "select count(distinct step) from ops.step_metrics where run_id = :r", r=RUN
    ) == [(3,)]
    assert received == []


def test_a_failed_step_keeps_the_run_open_and_alerts_once_at_the_end(env, monkeypatch, tmp_path):
    engine, received = env
    cli.main(["start-run", "--run-id", RUN])
    monkeypatch.setenv("DATA_DIR", str(tmp_path))  # no source files: extract fails
    get_settings.cache_clear()

    assert cli.main(["extract", "--run-id", RUN]) == 1
    assert cli.main(["extract", "--run-id", RUN]) == 1  # the retry fails the same way

    # Still open for the orchestrator's retries, with the error noted, and nobody paged yet.
    assert status(engine)[0][0] == "running"
    assert "no file for source" in status(engine)[0][1]
    assert received == []

    assert cli.main(["finish-run", "--run-id", RUN, "--status", "failed"]) == 0

    assert status(engine)[0][0] == "failed"
    assert len(received) == 1
    assert RUN in received[0]["text"] and "no file for source" in received[0]["text"]


def test_finishing_a_run_that_never_started_still_records_the_failure(env):
    engine, received = env  # e.g. the migrate task failed, so start_run never ran

    assert cli.main(["finish-run", "--run-id", RUN, "--status", "failed"]) == 0

    assert status(engine)[0][0] == "failed"
    assert len(received) == 1


def test_a_cleared_run_reopens(env):
    engine, _ = env
    cli.main(["start-run", "--run-id", RUN])
    cli.main(["finish-run", "--run-id", RUN, "--status", "failed", "--error", "boom"])

    assert cli.main(["start-run", "--run-id", RUN]) == 0

    assert status(engine) == [("running", None)]


def test_as_of_date_can_be_overridden_for_a_backfill(monkeypatch):
    monkeypatch.setenv("AS_OF_DATE", "2026-01-31")
    get_settings.cache_clear()
    try:
        config = load_pipeline_config(
            Path(__file__).resolve().parents[2] / "conf" / "pipeline.yaml"
        )
    finally:
        get_settings.cache_clear()

    assert config.as_of_date == date(2026, 1, 31)
