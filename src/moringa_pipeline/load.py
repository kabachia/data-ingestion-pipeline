"""Load: build the star schema from staging, as an upsert of changed rows only.

The load recomputes every dimension and fact from the current version of each staging
record (``staging.current_*``), then upserts on natural keys, writing only rows whose values
changed. Derived values that depend on other rows (person matching, the program version on
the event date, lead intake attribution, the primary lead per person) therefore stay right
when an incremental file adds or changes records. Running the load twice on the same input
changes nothing.

Everything happens in one transaction: the SQL files in ``sql/load`` run in name order, and
either all of them commit or none do, so the warehouse never shows a half-finished load.
A file that loses rows on the way (a staging row with no matching dimension) fails the load.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from sqlalchemy import Connection, Engine, text

from moringa_pipeline.runs import StepMetric, record_step
from moringa_pipeline.settings import PipelineConfig
from moringa_pipeline.transform.fx import load_fx_rates
from moringa_pipeline.transform.mappings import load_mappings
from moringa_pipeline.transform.normalise import slug

log = logging.getLogger(__name__)

STEP = "load"


class LoadError(RuntimeError):
    pass


@dataclass(frozen=True)
class TableLoad:
    name: str  # SQL file stem, e.g. 60_fct_lead
    rows_in: int  # rows the table should hold from staging
    rows_matched: int  # rows that found all their dimensions
    inserted: int
    updated: int


def load_files() -> list[tuple[str, str]]:
    folder = resources.files("moringa_pipeline") / "sql" / "load"
    files = sorted(f for f in folder.iterdir() if f.name.endswith(".sql"))
    return [(f.name.removesuffix(".sql"), f.read_text(encoding="utf-8")) for f in files]


def _execute(conn: Connection, sql: str, params: dict) -> tuple | None:
    """Run one SQL file. Files that use %(name)s placeholders get the parameters."""
    cursor = conn.connection.driver_connection.cursor()
    if "%(" in sql:
        cursor.execute(sql, params)
    else:
        cursor.execute(sql)
    return cursor.fetchone() if cursor.description else None


def _load_reference(conn: Connection, config: PipelineConfig) -> None:
    """Channels for this transaction (from mappings.yaml) and FX rates (from fx_rates.csv)."""
    mappings = load_mappings(Path(config.mappings_file))
    conn.execute(
        text(
            "create temp table tmp_channels (channel text primary key, is_paid boolean not null, "
            "placeholder_code text not null) on commit drop"
        )
    )
    conn.execute(
        text("insert into tmp_channels values (:channel, :is_paid, :code)"),
        [
            {"channel": name, "is_paid": cfg.paid, "code": f"none-{slug(name)}"}
            for name, cfg in mappings.channels.items()
        ],
    )
    fx = load_fx_rates(Path(config.fx_rates_file))
    conn.execute(
        text(
            "insert into ref.fx_rate (currency, valid_from, rate_to_kes, rate_source) "
            "values (:currency, :valid_from, :rate_to_kes, :rate_source) "
            "on conflict (currency, valid_from) do update "
            "set rate_to_kes = excluded.rate_to_kes, rate_source = excluded.rate_source"
        ),
        [vars(rate) for rate in fx.rates],
    )


def load(engine: Engine, run_id: str, config: PipelineConfig) -> list[TableLoad]:
    started = datetime.now(UTC)
    results: list[TableLoad] = []
    with engine.begin() as conn:
        _load_reference(conn, config)
        for name, sql in load_files():
            row = _execute(conn, sql, {"run_id": run_id})
            if row is None:
                continue  # a helper step, e.g. building the person identity table
            result = TableLoad(name, *row)
            if result.rows_matched != result.rows_in:
                raise LoadError(
                    f"{name}: {result.rows_in} staging rows but only {result.rows_matched} "
                    "found all their dimensions"
                )
            log.info(
                "table loaded",
                extra={
                    "step": STEP,
                    "table": name,
                    "rows_in": result.rows_in,
                    "inserted": result.inserted,
                    "updated": result.updated,
                },
            )
            results.append(result)
        conn.execute(
            text(
                "update ops.source_files set loaded_run_id = :run_id, loaded_at = now() "
                "where transformed_at is not null "
                "and (loaded_at is null or loaded_at < transformed_at)"
            ),
            {"run_id": run_id},
        )

    finished = datetime.now(UTC)
    for result in results:
        table = result.name.split("_", 1)[1]
        record_step(
            engine,
            run_id,
            # rows_out: rows of this table that are in the warehouse after the load. How
            # many were actually written (inserted or changed) is in the log.
            StepMetric(STEP, table, result.rows_in, result.rows_matched, started, finished),
        )
    return results
