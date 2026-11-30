"""Pipeline run bookkeeping: one row in ops.pipeline_runs per run, and per-step row counts.

A run is either owned by one command (``pipeline_run`` starts and finishes it), or created
by an orchestrator and shared by several step commands, each passing the same run ID.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import Engine, text

from moringa_pipeline.logging_setup import new_run_id, set_run_id

log = logging.getLogger(__name__)

_MAX_ERROR_LENGTH = 2000


class RunNotOpenError(RuntimeError):
    pass


def start_run(
    engine: Engine,
    as_of_date: date,
    run_id: str | None = None,
    orchestrator_run_id: str | None = None,
) -> str:
    """Insert a 'running' row and make its ID the current run ID for logging."""
    if run_id:
        set_run_id(run_id)
    else:
        run_id = new_run_id()
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into ops.pipeline_runs (run_id, orchestrator_run_id, as_of_date) "
                "values (:run_id, :orch, :as_of)"
            ),
            {"run_id": run_id, "orch": orchestrator_run_id, "as_of": as_of_date},
        )
    log.info("run started", extra={"as_of_date": as_of_date.isoformat()})
    return run_id


def finish_run(engine: Engine, run_id: str, status: str, error: str | None = None) -> None:
    """Close a run. Without a new error, a failed run keeps the error a step recorded."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "update ops.pipeline_runs "
                "set status = :status, finished_at = now(), "
                "error_message = case when :status = 'success' then null "
                "                     else coalesce(:error, error_message) end "
                "where run_id = :run_id"
            ),
            {"status": status, "error": error and error[:_MAX_ERROR_LENGTH], "run_id": run_id},
        )
    log.log(
        logging.INFO if status == "success" else logging.ERROR,
        "run finished",
        extra={"status": status},
    )


def open_run(
    engine: Engine, run_id: str, as_of_date: date, orchestrator_run_id: str | None = None
) -> None:
    """Open a run with an ID chosen by the orchestrator. Safe to repeat.

    A retried start task finds its run already open and carries on. A run cleared and
    started again in the orchestrator reopens its row, so its history stays in one place.
    """
    set_run_id(run_id)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into ops.pipeline_runs (run_id, orchestrator_run_id, as_of_date) "
                "values (:run_id, :orch, :as_of) "
                "on conflict (run_id) do update set status = 'running', finished_at = null, "
                "error_message = null, as_of_date = excluded.as_of_date"
            ),
            {"run_id": run_id, "orch": orchestrator_run_id, "as_of": as_of_date},
        )
    log.info("run opened", extra={"as_of_date": as_of_date.isoformat()})


def record_error(engine: Engine, run_id: str, error: str) -> None:
    """Note a step's error on a run that stays open (its orchestrator may retry the step)."""
    with engine.begin() as conn:
        conn.execute(
            text("update ops.pipeline_runs set error_message = :error where run_id = :run_id"),
            {"error": error[:_MAX_ERROR_LENGTH], "run_id": run_id},
        )


def ensure_open(engine: Engine, run_id: str) -> None:
    """Check that a run created elsewhere exists and is still running, then adopt its ID."""
    with engine.connect() as conn:
        status = conn.execute(
            text("select status from ops.pipeline_runs where run_id = :r"), {"r": run_id}
        ).scalar_one_or_none()
    if status != "running":
        raise RunNotOpenError(f"run {run_id!r} is {status or 'unknown'}, expected 'running'")
    set_run_id(run_id)


@contextmanager
def pipeline_run(
    engine: Engine, as_of_date: date, orchestrator_run_id: str | None = None
) -> Iterator[str]:
    """Run a block as one pipeline run: 'success' if it finishes, 'failed' if it raises."""
    run_id = start_run(engine, as_of_date, orchestrator_run_id=orchestrator_run_id)
    try:
        yield run_id
    except BaseException as exc:
        finish_run(engine, run_id, "failed", f"{type(exc).__name__}: {exc}")
        raise
    finish_run(engine, run_id, "success")


@dataclass(frozen=True)
class StepMetric:
    step: str
    source: str
    rows_in: int
    rows_out: int
    started_at: datetime
    finished_at: datetime
    rows_rejected: int = 0


def record_step(engine: Engine, run_id: str, metric: StepMetric) -> None:
    """Store a step's row counts. Re-recording the same run/step/source replaces the row."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into ops.step_metrics (run_id, step, source, rows_in, rows_out, "
                "rows_rejected, started_at, finished_at) "
                "values (:run_id, :step, :source, :rows_in, :rows_out, :rows_rejected, "
                ":started_at, :finished_at) "
                "on conflict (run_id, step, source) do update set "
                "rows_in = excluded.rows_in, rows_out = excluded.rows_out, "
                "rows_rejected = excluded.rows_rejected, "
                "started_at = excluded.started_at, finished_at = excluded.finished_at"
            ),
            {"run_id": run_id, **vars(metric)},
        )
    log.info(
        "step finished",
        extra={
            "step": metric.step,
            "source": metric.source,
            "rows_in": metric.rows_in,
            "rows_out": metric.rows_out,
            "rows_rejected": metric.rows_rejected,
        },
    )
