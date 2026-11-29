"""Structured logging with a run ID on every line.

Each pipeline run gets a ``run_id``. It lives in a context variable, so every log line
written during the run carries it without passing it around. Extra fields go in
``extra=``, for example::

    log.info("rows loaded", extra={"step": "extract", "source": "leads", "rows": 20000})

which, with the JSON format, prints one line like::

    {"ts": "...", "level": "INFO", "logger": "...", "msg": "rows loaded",
     "run_id": "...", "step": "extract", "source": "leads", "rows": 20000}
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

_run_id: ContextVar[str | None] = ContextVar("run_id", default=None)

# Attributes every LogRecord has; anything else on a record came from ``extra=``.
_STANDARD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {
    "message",
    "asctime",
    "taskName",
}


def new_run_id() -> str:
    """Start a new run: generate an ID, store it for this context, and return it."""
    run_id = uuid.uuid4().hex
    _run_id.set(run_id)
    return run_id


def set_run_id(run_id: str) -> None:
    """Reuse a run ID made elsewhere, e.g. one passed in by an Airflow task."""
    _run_id.set(run_id)


def get_run_id() -> str | None:
    return _run_id.get()


def _extra_fields(record: logging.LogRecord) -> dict[str, object]:
    return {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "run_id": get_run_id(),
        }
        payload.update(_extra_fields(record))
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class ConsoleFormatter(logging.Formatter):
    """Readable single-line format for local runs: same fields, as key=value."""

    def format(self, record: logging.LogRecord) -> str:
        fields = {"run_id": get_run_id(), **_extra_fields(record)}
        kv = " ".join(f"{k}={v}" for k, v in fields.items() if v is not None)
        line = f"{record.levelname:<7} {record.name}: {record.getMessage()}"
        if kv:
            line += f"  [{kv}]"
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def configure_logging(level: str = "INFO", fmt: str = "json") -> None:
    """Send all logs to stdout in one format. Safe to call more than once."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if fmt == "json" else ConsoleFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
