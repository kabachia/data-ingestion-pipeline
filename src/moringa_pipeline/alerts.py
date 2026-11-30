"""Alerts when a pipeline run fails.

Alerts go to a Slack incoming webhook when SLACK_WEBHOOK_URL is set. Without it (local
development, CI) the alert is written to the log as a stub, so nothing is sent by accident.
Either way the run is marked failed in ops.pipeline_runs, which the dashboard shows.

Sending an alert never raises: a broken webhook must not hide the original failure.
"""

from __future__ import annotations

import json
import logging
import urllib.request

from moringa_pipeline.settings import Settings, get_settings

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10


def build_message(
    title: str, run_id: str | None, error: str, failed_checks: list | None, environment: str
) -> dict:
    """Slack message: what failed, in which run, and the first broken checks."""
    lines = [f":rotating_light: *{title}* ({environment})", f"Run: `{run_id or 'unknown'}`"]
    lines.append(f"Error: {error[:500]}")
    for check in (failed_checks or [])[:10]:
        lines.append(f"• `{check.name}`: observed {check.observed}, allowed {check.threshold}")
    lines.append("Details: ops.pipeline_runs and ops.dq_results in the warehouse.")
    return {"text": "\n".join(lines)}


def send_alert(
    title: str,
    run_id: str | None,
    error: str,
    failed_checks: list | None = None,
    settings: Settings | None = None,
) -> bool:
    """Send the alert. Returns True if a webhook accepted it."""
    settings = settings or get_settings()
    message = build_message(title, run_id, error, failed_checks, settings.alert_environment)
    if settings.slack_webhook_url is None:
        log.error("alert (stub, SLACK_WEBHOOK_URL not set)", extra={"alert": message["text"]})
        return False
    request = urllib.request.Request(
        settings.slack_webhook_url.get_secret_value(),
        data=json.dumps(message).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            ok = 200 <= response.status < 300
    except Exception:
        log.exception("alert could not be sent", extra={"alert": message["text"]})
        return False
    log.info("alert sent", extra={"status": "sent" if ok else "rejected"})
    return ok
