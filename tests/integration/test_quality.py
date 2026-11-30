"""Data-quality checks on a loaded warehouse, and how a broken check surfaces."""

import shutil
from datetime import date

import pytest
import yaml
from sqlalchemy import text
from tests.integration.test_pipeline import CONFIG, FIXTURE, rows, run_pipeline
from tests.test_quality import webhook  # noqa: F401  (fixture)

from moringa_pipeline import cli
from moringa_pipeline.quality import DataQualityError, run_checks
from moringa_pipeline.runs import pipeline_run
from moringa_pipeline.settings import get_settings

pytestmark = pytest.mark.integration

# The fixture's records run from December 2025 to May 2026, so no single "today" makes every
# freshness check pass without some records being in the future. The fixture tests use a
# "today" just after its last record with freshness left out; freshness has its own test.
FIXTURE_CONFIG = CONFIG.model_copy(update={"as_of_date": date(2026, 5, 5)})


@pytest.fixture
def config(tmp_path):
    checks = yaml.safe_load(CONFIG.dq_checks_file.read_text())["checks"]
    path = tmp_path / "checks_without_freshness.yaml"
    path.write_text(yaml.safe_dump({"checks": [c for c in checks if c["type"] != "freshness"]}))
    return FIXTURE_CONFIG.model_copy(update={"dq_checks_file": path})


@pytest.fixture
def loaded(clean_engine, tmp_path):
    for csv in FIXTURE.glob("*.csv"):
        shutil.copy(csv, tmp_path)
    run_pipeline(clean_engine, tmp_path)
    return clean_engine


def check(engine, config):
    with pipeline_run(engine, config.as_of_date) as run_id:
        return run_id, run_checks(engine, run_id, config)


def test_a_clean_load_passes_every_critical_check(loaded, config):
    run_id, results = check(loaded, config)

    broken = {r.name: r.severity for r in results if r.broken}
    # Known, reported, and not stopping the run: the fixture rejects a row in three sources
    # on purpose, its unknown-student payment T-4 is a fifth of collections, and it has spend
    # for Facebook in two months but Google in only one.
    assert broken == {
        "reject_rate:leads": "warning",
        "reject_rate:applications": "warning",
        "reject_rate:payments": "warning",
        "unallocated_payment_share": "warning",
        "campaign_months_missing_spend": "warning",
    }
    stored = rows(loaded, "select count(*) from ops.dq_results where run_id = :r", r=run_id)
    assert stored == [(len(results),)]


def test_a_lost_row_fails_reconciliation_and_the_run(loaded, config):
    with loaded.begin() as conn:
        conn.execute(text("delete from dw.fct_lead where lead_id = 'L-4'"))

    with pytest.raises(DataQualityError) as error:
        check(loaded, config)

    assert [r.name for r in error.value.failed] == ["row_count_match:leads"]
    assert rows(
        loaded,
        "select r.status, d.status, d.observed_value, d.details ->> 'warehouse_rows' "
        "from ops.dq_results d join ops.pipeline_runs r using (run_id) "
        "where d.check_name = 'row_count_match:leads'",
    ) == [("failed", "fail", 1, "4")]


def test_stale_data_fails_freshness(loaded):
    # All the shipped checks, with "today" months after the fixture's last record.
    later = CONFIG.model_copy(update={"as_of_date": date(2026, 11, 20)})

    with pytest.raises(DataQualityError) as error:
        check(loaded, later)

    assert {r.name for r in error.value.failed} == {
        "freshness:dw.fct_lead.created_date",
        "freshness:dw.fct_payment.payment_date",
        "freshness:dw.fct_campaign_spend.month_start",
    }


def test_a_check_that_errors_counts_as_a_failure(loaded, tmp_path):
    checks = tmp_path / "checks.yaml"
    checks.write_text(
        yaml.safe_dump(
            {"checks": [{"type": "sql", "name": "broken", "sql": "select * from no_such_table"}]}
        )
    )

    with pytest.raises(DataQualityError) as error:
        check(loaded, FIXTURE_CONFIG.model_copy(update={"dq_checks_file": checks}))

    assert error.value.failed[0].status == "error"
    assert "no_such_table" in error.value.failed[0].details["error"]


def test_cli_failure_alerts_the_webhook(loaded, webhook, monkeypatch):  # noqa: F811
    url, received = webhook
    with loaded.begin() as conn:
        conn.execute(text("delete from dw.fct_payment where transaction_id = 'T-4'"))
    monkeypatch.setenv("WAREHOUSE_DB", loaded.url.database)
    monkeypatch.setenv("SLACK_WEBHOOK_URL", url)
    monkeypatch.setenv("ALERT_ENVIRONMENT", "test")
    get_settings.cache_clear()
    try:
        exit_code = cli.main(["check"])
    finally:
        get_settings.cache_clear()

    assert exit_code == 1
    assert len(received) == 1
    assert "check failed" in received[0]["text"] and "(test)" in received[0]["text"]
    assert "row_count_match:payments" in received[0]["text"]
