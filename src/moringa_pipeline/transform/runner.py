"""Run the cleaning rules over landed batches and write staging and ops.rejects.

Each landed file (batch) is transformed once. Its clean rows go to staging.<source>, its
failed rows to ops.rejects with a reason code and the raw record. Both writes, and marking
the batch as transformed, happen in one transaction per batch, so a crash leaves the batch
pending and a retry redoes it from scratch. ``full_refresh`` re-transforms every batch,
e.g. after a cleaning rule changes.

Reconciliation: for every batch, rows in raw = rows in staging + rows rejected, or the run
fails.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy import Engine, text

from moringa_pipeline.runs import StepMetric, record_step
from moringa_pipeline.settings import PipelineConfig
from moringa_pipeline.transform.fx import load_fx_rates
from moringa_pipeline.transform.mappings import load_mappings
from moringa_pipeline.transform.sources import (
    CLEANERS,
    STAGING_COLUMNS,
    SourceResult,
    TransformContext,
)

log = logging.getLogger(__name__)

STEP = "transform"
# Sources whose cleaning checks values against the intake reference table.
NEEDS_INTAKES = {"applications"}


class TransformError(RuntimeError):
    pass


def row_hash(values: list[object]) -> str:
    """Stable hash of a cleaned row. None is distinguished from the string 'None'."""
    joined = "\x1f".join("\\N" if v is None or v is pd.NA else str(v) for v in values)
    return hashlib.md5(joined.encode("utf-8")).hexdigest()


def _pending_batches(engine: Engine, source: str, full_refresh: bool) -> list[tuple[int, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "select batch_id, file_name from ops.source_files "
                "where source = :source and (:full or transformed_run_id is null) "
                "order by batch_id"
            ),
            {"source": source, "full": full_refresh},
        )
        return [(r.batch_id, r.file_name) for r in rows]


def _read_raw(engine: Engine, source: str, columns: list[str], batch_id: int) -> pd.DataFrame:
    query = sql.SQL(
        "select {cols}, _source_row_number from raw.{table} "
        "where _batch_id = %s order by _source_row_number"
    ).format(cols=sql.SQL(", ").join(map(sql.Identifier, columns)), table=sql.Identifier(source))
    with engine.connect() as conn:
        cursor = conn.connection.driver_connection.cursor()
        rows = cursor.execute(query, [batch_id]).fetchall()
    return pd.DataFrame(rows, columns=[*columns, "_source_row_number"], dtype=object)


def _intake_codes(engine: Engine) -> frozenset[str]:
    with engine.connect() as conn:
        codes = conn.execute(text("select distinct intake_code from staging.intakes")).scalars()
        return frozenset(codes)


def _values(row: tuple) -> list[object]:
    return [None if v is None or (not isinstance(v, str) and pd.isna(v)) else v for v in row]


def _write_batch(
    engine: Engine,
    run_id: str,
    source: str,
    batch_id: int,
    file_name: str,
    raw: pd.DataFrame,
    result: SourceResult,
    source_columns: list[str],
) -> None:
    columns = STAGING_COLUMNS[source]
    raw_by_row = raw.set_index("_source_row_number")[source_columns]

    with engine.begin() as conn:
        cursor = conn.connection.driver_connection.cursor()
        params = {"batch_id": batch_id}
        conn.execute(text(f'delete from staging."{source}" where _batch_id = :batch_id'), params)
        conn.execute(text("delete from ops.rejects where batch_id = :batch_id"), params)

        copy_staging = sql.SQL("copy staging.{} ({}) from stdin").format(
            sql.Identifier(source),
            sql.SQL(", ").join(
                map(
                    sql.Identifier,
                    [*columns, "_batch_id", "_source_row_number", "_row_hash", "_run_id"],
                )
            ),
        )
        with cursor.copy(copy_staging) as copy:
            for row in result.clean[[*columns, "_source_row_number"]].itertuples(index=False):
                values = _values(row)
                business, number = values[:-1], values[-1]
                copy.write_row([*business, batch_id, number, row_hash(business), run_id])

        copy_rejects = sql.SQL(
            "copy ops.rejects (run_id, batch_id, source, source_file, source_row_number, "
            "reason_code, reason_detail, raw_record) from stdin"
        )
        with cursor.copy(copy_rejects) as copy:
            rejects = result.rejects
            for number, code, detail in zip(
                rejects["_source_row_number"],
                rejects["reason_code"],
                rejects["reason_detail"],
                strict=True,
            ):
                record = raw_by_row.loc[number].to_dict()
                copy.write_row(
                    [run_id, batch_id, source, file_name, number, code, detail, Jsonb(record)]
                )

        conn.execute(
            text(
                "update ops.source_files set transformed_run_id = :run_id, transformed_at = now(), "
                "loaded_run_id = null, loaded_at = null where batch_id = :batch_id"
            ),
            {"run_id": run_id, "batch_id": batch_id},
        )


def transform(
    engine: Engine,
    run_id: str,
    config: PipelineConfig,
    only: list[str] | None = None,
    full_refresh: bool = False,
) -> list[StepMetric]:
    """Transform pending batches for every source (or only the named ones)."""
    mappings = load_mappings(Path(config.mappings_file))
    fx = load_fx_rates(Path(config.fx_rates_file))
    sources = config.all_sources()
    unknown = set(only or []) - set(sources)
    if unknown:
        raise TransformError(f"unknown source(s): {sorted(unknown)}")

    metrics = []
    for source, source_config in sources.items():
        if only and source not in only:
            continue
        started = datetime.now(UTC)
        batches = _pending_batches(engine, source, full_refresh)

        intake_codes: frozenset[str] = frozenset()
        if source in NEEDS_INTAKES and batches:
            intake_codes = _intake_codes(engine)
            if not intake_codes:
                raise TransformError(
                    f"{source} needs the intakes reference table; transform it first"
                )
        ctx = TransformContext(config.as_of_date, mappings, fx, intake_codes)

        rows_in = rows_out = rows_rejected = 0
        reasons: Counter[str] = Counter()
        for batch_id, file_name in batches:
            raw = _read_raw(engine, source, source_config.columns, batch_id)
            result = CLEANERS[source](raw, ctx)
            if len(result.clean) + len(result.rejects) != len(raw):
                raise TransformError(
                    f"{source} batch {batch_id}: {len(raw)} rows in, but {len(result.clean)} "
                    f"clean + {len(result.rejects)} rejected"
                )
            _write_batch(
                engine, run_id, source, batch_id, file_name, raw, result, source_config.columns
            )
            rows_in += len(raw)
            rows_out += len(result.clean)
            rows_rejected += len(result.rejects)
            reasons.update(result.rejects["reason_code"])
            log.info(
                "batch transformed",
                extra={
                    "step": STEP,
                    "source": source,
                    "batch_id": batch_id,
                    "rows_in": len(raw),
                    "rows_out": len(result.clean),
                    "rows_rejected": len(result.rejects),
                },
            )

        if reasons:
            log.warning(
                "rows quarantined",
                extra={"step": STEP, "source": source, "reasons": dict(reasons.most_common())},
            )
        metric = StepMetric(
            STEP, source, rows_in, rows_out, started, datetime.now(UTC), rows_rejected
        )
        record_step(engine, run_id, metric)
        metrics.append(metric)
    return metrics
