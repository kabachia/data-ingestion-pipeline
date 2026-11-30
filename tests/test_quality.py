"""Check definitions and alert delivery (no database needed)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from pydantic import ValidationError

from moringa_pipeline.alerts import build_message, send_alert
from moringa_pipeline.quality import CheckResult, CheckSpec, load_checks
from moringa_pipeline.settings import Settings

CHECKS_FILE = Path(__file__).resolve().parents[1] / "conf" / "dq_checks.yaml"


def test_the_shipped_checks_cover_every_required_kind():
    checks = load_checks(CHECKS_FILE)
    kinds = {c.type for c in checks}

    # The five kinds the brief asks for, plus business rules.
    assert {"not_null", "unique", "relationship", "accepted_values", "row_count_match",
            "freshness", "sql"} <= kinds  # fmt: skip
    reconciled = {c.source for c in checks if c.type == "row_count_match"}
    assert reconciled == {
        "leads",
        "applications",
        "payments",
        "campaigns",
        "program_fees",
        "intakes",
    }
    assert all(c.severity == "critical" for c in checks if c.type in {"unique", "relationship"})


@pytest.mark.parametrize(
    "spec",
    [
        {"type": "not_null", "table": "dw.fct_lead"},  # no column
        {"type": "not_null", "table": "dw.fct_lead; drop table x", "column": "lead_id"},
        {"type": "unique", "table": "dw.fct_lead", "columns": ["lead_id", "1=1 or"]},
        {"type": "sql", "sql": "select 1 as observed"},  # sql checks need a name
        {"type": "row_count", "source": "leads"},  # unknown type
    ],
)
def test_bad_check_definitions_are_refused(spec):
    with pytest.raises(ValidationError):
        CheckSpec.model_validate(spec)


def test_generated_names_and_queries():
    unique = CheckSpec(type="unique", table="dw.fct_payment", columns=["transaction_id"])
    match = CheckSpec(type="row_count_match", source="leads", table="dw.fct_lead")

    assert unique.check_name == "unique:dw.fct_payment.transaction_id"
    assert "group by transaction_id having count(*) > 1" in unique.query()[0]
    assert match.check_name == "row_count_match:leads"
    assert match.query()[1] == {"source": "leads"}


FAILED = [CheckResult("row_count_match:leads", "critical", "fail", 3.0, 0.0)]


def test_alert_message_names_the_run_and_the_failed_checks():
    text = build_message("Pipeline failed", "run-1", "boom", FAILED, "staging")["text"]

    assert "Pipeline failed" in text and "(staging)" in text
    assert "`run-1`" in text
    assert "`row_count_match:leads`: observed 3.0, allowed 0.0" in text


@pytest.fixture
def webhook():
    """A local stand-in for Slack that records what it receives."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/hook", received
    server.shutdown()


def test_alert_is_posted_to_the_webhook(webhook):
    url, received = webhook
    settings = Settings(_env_file=None, slack_webhook_url=url, alert_environment="test")

    assert send_alert("Pipeline failed", "run-1", "boom", FAILED, settings=settings)
    assert len(received) == 1 and "row_count_match:leads" in received[0]["text"]


def test_without_a_webhook_the_alert_is_only_logged(caplog):
    settings = Settings(_env_file=None, slack_webhook_url=None)

    assert send_alert("Pipeline failed", "run-1", "boom", settings=settings) is False
    assert "alert (stub" in caplog.text


def test_a_blank_webhook_setting_means_no_webhook(monkeypatch):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "  ")

    assert Settings(_env_file=None).slack_webhook_url is None


def test_an_unreachable_webhook_does_not_raise(caplog):
    settings = Settings(_env_file=None, slack_webhook_url="http://127.0.0.1:9/nothing-here")

    assert send_alert("Pipeline failed", "run-1", "boom", settings=settings) is False
    assert "alert could not be sent" in caplog.text
