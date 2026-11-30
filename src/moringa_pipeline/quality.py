"""Data-quality checks defined in conf/dq_checks.yaml.

A check is turned into one SQL query returning a row whose ``observed`` column is the
measured number; other columns go to ``details``. It passes when observed <= max. Every
result is written to ops.dq_results for the run. After all checks have run, a failed (or
erroring) critical check raises DataQualityError, which fails the run and alerts; failed
warnings are logged and recorded only.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, model_validator
from sqlalchemy import Engine, text

from moringa_pipeline.settings import PipelineConfig

log = logging.getLogger(__name__)

STEP = "check"
_TABLE = re.compile(r"^[a-z_]+\.[a-z_]+$")
_COLUMN = re.compile(r"^[a-z_][a-z0-9_]*$")


class DataQualityError(RuntimeError):
    def __init__(self, failed: list[CheckResult]):
        self.failed = failed
        names = ", ".join(f"{r.name} (observed {r.observed}, max {r.threshold})" for r in failed)
        super().__init__(f"{len(failed)} critical data-quality check(s) failed: {names}")


class CheckSpec(BaseModel):
    type: Literal[
        "not_null", "unique", "relationship", "accepted_values", "row_count_match",
        "reject_rate", "freshness", "sql",
    ]  # fmt: skip
    name: str | None = None
    severity: Literal["critical", "warning"] = "critical"
    description: str | None = None
    max: float = 0
    table: str | None = None
    column: str | None = None
    columns: list[str] | None = None
    to: str | None = None
    field: str | None = None
    values: list[str] | None = None
    source: str | None = None
    sql: str | None = None

    @model_validator(mode="after")
    def _check(self) -> CheckSpec:
        needs = {
            "not_null": ["table", "column"],
            "unique": ["table", "columns"],
            "relationship": ["table", "column", "to", "field"],
            "accepted_values": ["table", "column", "values"],
            "row_count_match": ["source", "table"],
            "reject_rate": ["source"],
            "freshness": ["table", "column"],
            "sql": ["name", "sql"],
        }[self.type]
        missing = [n for n in needs if getattr(self, n) is None]
        if missing:
            raise ValueError(f"{self.type} check needs {missing}")
        # Names below are put into SQL, so they must be plain identifiers.
        for table in (self.table, self.to):
            if table and not _TABLE.match(table):
                raise ValueError(f"not a schema.table name: {table!r}")
        for column in [self.column, self.field, self.source, *(self.columns or [])]:
            if column and not _COLUMN.match(column):
                raise ValueError(f"not a column name: {column!r}")
        return self

    @property
    def check_name(self) -> str:
        if self.name:
            return self.name
        target = self.table or ""
        detail = self.column or ",".join(self.columns or []) or self.source or ""
        if self.type in ("row_count_match", "reject_rate"):
            return f"{self.type}:{self.source}"
        return f"{self.type}:{target}.{detail}"

    def query(self) -> tuple[str, dict]:
        """SQL returning one row with an ``observed`` column, and its parameters."""
        t, c = self.table, self.column
        match self.type:
            case "not_null":
                return f"select count(*) as observed from {t} where {c} is null", {}
            case "unique":
                cols = ", ".join(self.columns or [])
                return (
                    f"select count(*) as observed from (select {cols} from {t} "
                    f"group by {cols} having count(*) > 1) duplicates",
                    {},
                )
            case "relationship":
                return (
                    f"select count(*) as observed from {t} f where f.{c} is not null and not "
                    f"exists (select 1 from {self.to} d where d.{self.field} = f.{c})",
                    {},
                )
            case "accepted_values":
                return (
                    f"select count(*) as observed, array_agg(distinct {c}::text) as unexpected "
                    f"from {t} where {c} is not null and not ({c}::text = any(:values))",
                    {"values": self.values},
                )
            case "row_count_match":
                s = self.source
                return (
                    f"with counts as (select "
                    f"(select count(*) from raw.{s}) as raw_rows, "
                    f"(select count(*) from staging.{s}) as staging_rows, "
                    f"(select count(*) from ops.rejects where source = :source) as rejected_rows, "
                    f"(select count(*) from staging.current_{s}) as current_rows, "
                    f"(select count(*) from {t}) as warehouse_rows) "
                    f"select abs(raw_rows - staging_rows - rejected_rows) "
                    f"+ abs(current_rows - warehouse_rows) as observed, * from counts",
                    {"source": s},
                )
            case "reject_rate":
                s = self.source
                return (
                    f"select coalesce(r.n::numeric / nullif(w.n, 0), 0) as observed, "
                    f"r.n as rejected_rows, w.n as raw_rows "
                    f"from (select count(*) n from ops.rejects where source = :source) r, "
                    f"(select count(*) n from raw.{s}) w",
                    {"source": s},
                )
            case "freshness":
                return (
                    f"select cast(:as_of_date as date) - max({c})::date as observed, "
                    f"max({c})::date as newest from {t}",
                    {},
                )
            case "sql":
                return self.sql or "", {}
        raise AssertionError(self.type)


@dataclass
class CheckResult:
    name: str
    severity: str
    status: str  # pass, fail or error
    observed: float | None
    threshold: float
    details: dict = field(default_factory=dict)

    @property
    def broken(self) -> bool:
        return self.status != "pass"


def load_checks(path: Path) -> list[CheckSpec]:
    with open(path, encoding="utf-8") as fh:
        checks = [CheckSpec.model_validate(c) for c in yaml.safe_load(fh)["checks"]]
    names = [c.check_name for c in checks]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        raise ValueError(f"duplicate check names: {sorted(duplicates)}")
    return checks


def _jsonable(value: object) -> object:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    return value if isinstance(value, int | float | str | bool | type(None)) else str(value)


def run_check(engine: Engine, spec: CheckSpec, as_of_date) -> CheckResult:
    sql, params = spec.query()
    params = {**params, "as_of_date": as_of_date} if ":as_of_date" in sql else params
    try:
        with engine.connect() as conn:
            row = dict(conn.execute(text(sql), params).mappings().one())
    except Exception as exc:  # a broken check is itself a failure, never a silent pass
        log.exception("check errored", extra={"step": STEP, "check": spec.check_name})
        return CheckResult(spec.check_name, spec.severity, "error", None, spec.max,
                           {"error": f"{type(exc).__name__}: {exc}"})  # fmt: skip
    observed = row.pop("observed")
    observed = float(observed) if observed is not None else None
    status = "pass" if observed is not None and observed <= spec.max else "fail"
    details = {k: _jsonable(v) for k, v in row.items()}
    if spec.description:
        details["description"] = " ".join(spec.description.split())
    return CheckResult(spec.check_name, spec.severity, status, observed, spec.max, details)


def _store(engine: Engine, run_id: str, results: list[CheckResult]) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into ops.dq_results (run_id, check_name, severity, status, "
                "observed_value, threshold, details) "
                "values (:run_id, :name, :severity, :status, :observed, :threshold, "
                "cast(:details as jsonb)) "
                "on conflict (run_id, check_name) do update set severity = excluded.severity, "
                "status = excluded.status, observed_value = excluded.observed_value, "
                "threshold = excluded.threshold, details = excluded.details, checked_at = now()"
            ),
            [
                {
                    "run_id": run_id,
                    "name": r.name,
                    "severity": r.severity,
                    "status": r.status,
                    "observed": r.observed,
                    "threshold": r.threshold,
                    "details": json.dumps(r.details),
                }
                for r in results
            ],  # fmt: skip
        )


def run_checks(engine: Engine, run_id: str, config: PipelineConfig) -> list[CheckResult]:
    """Run every check, store the results, then fail if a critical check broke."""
    results = [
        run_check(engine, spec, config.as_of_date) for spec in load_checks(config.dq_checks_file)
    ]
    _store(engine, run_id, results)

    for result in results:
        if result.broken:
            log.log(
                logging.ERROR if result.severity == "critical" else logging.WARNING,
                "check failed",
                extra={"step": STEP, "check": result.name, "severity": result.severity,
                       "status": result.status, "observed": result.observed,
                       "threshold": result.threshold},
            )  # fmt: skip
    summary = {s: sum(r.status == s for r in results) for s in ("pass", "fail", "error")}
    log.info("checks finished", extra={"step": STEP, **summary, "total": len(results)})

    critical = [r for r in results if r.broken and r.severity == "critical"]
    if critical:
        raise DataQualityError(critical)
    return results


def failed_run_details(engine: Engine, run_id: str) -> tuple[str, list[CheckResult]]:
    """The error recorded on a run and its broken critical checks, for the alert."""
    with engine.connect() as conn:
        error = conn.execute(
            text("select error_message from ops.pipeline_runs where run_id = :r"), {"r": run_id}
        ).scalar_one_or_none()
        rows = conn.execute(
            text(
                "select check_name, severity, status, observed_value, threshold from "
                "ops.dq_results where run_id = :r and severity = 'critical' and status <> 'pass' "
                "order by check_name"
            ),
            {"r": run_id},
        ).all()
    checks = [
        CheckResult(r.check_name, r.severity, r.status,
                    None if r.observed_value is None else float(r.observed_value),
                    float(r.threshold))
        for r in rows
    ]  # fmt: skip
    return error or "no error recorded; see the orchestrator's task logs", checks
