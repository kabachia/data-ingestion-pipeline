"""Extract: land source CSV files in the raw schema, unchanged.

For each source in ``conf/pipeline.yaml``, every file in DATA_DIR matching its pattern is
landed unless a file with the same contents (SHA-256) was landed before. Values are stored
exactly as read: no trimming, no type conversion, empty fields stay empty strings. Cleaning
happens later, in the transform step, so the raw layer always shows what the source sent.

A file is rejected as a whole, and the run fails, when its header does not match the
configured columns or a record has the wrong number of fields. Those are file-level
problems; loading such a file would put values in the wrong columns.
"""

from __future__ import annotations

import csv
import hashlib
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from psycopg import sql
from sqlalchemy import Connection, Engine, text

from moringa_pipeline.runs import StepMetric, record_step
from moringa_pipeline.settings import PipelineConfig, SourceConfig

log = logging.getLogger(__name__)

STEP = "extract"


class ExtractError(RuntimeError):
    """A source file cannot be landed safely. Stops the run."""


@dataclass(frozen=True)
class LandedFile:
    source: str
    file_name: str
    file_sha256: str
    batch_id: int
    rows: int
    already_landed: bool


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_files(data_dir: Path, source: str, config: SourceConfig) -> list[Path]:
    """Files for a source, in name order. A source with no file at all is an error."""
    files = sorted(p for p in data_dir.glob(config.pattern) if p.is_file())
    if not files:
        raise ExtractError(f"no file for source {source!r} matches {data_dir / config.pattern}")
    return files


def read_records(path: Path, columns: list[str]) -> Iterator[tuple[int, list[str]]]:
    """Yield (record number, values in ``columns`` order) for each data record.

    The header is record 1, so data starts at 2. Columns may appear in any order in the
    file, but the set must match exactly. Blank lines are skipped. ``utf-8-sig`` drops a
    byte-order mark if a spreadsheet tool added one.
    """
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header is None:
            raise ExtractError(f"{path.name}: file is empty")
        if len(set(header)) != len(header) or set(header) != set(columns):
            missing = sorted(set(columns) - set(header))
            unexpected = sorted(set(header) - set(columns))
            raise ExtractError(
                f"{path.name}: header does not match the configured columns "
                f"(missing {missing}, unexpected {unexpected}, header {header})"
            )
        positions = [header.index(c) for c in columns]
        for number, row in enumerate(reader, start=2):
            if not row:
                continue
            if len(row) != len(header):
                raise ExtractError(
                    f"{path.name}: record {number} has {len(row)} fields, expected {len(header)}"
                )
            yield number, [row[i] for i in positions]


def _existing_batch(conn: Connection, source: str, sha: str) -> tuple[int, int] | None:
    row = conn.execute(
        text(
            "select batch_id, row_count from ops.source_files "
            "where source = :source and file_sha256 = :sha"
        ),
        {"source": source, "sha": sha},
    ).one_or_none()
    return (row.batch_id, row.row_count) if row else None


def land_file(
    engine: Engine, run_id: str, source: str, config: SourceConfig, path: Path
) -> LandedFile:
    """Land one file in raw.<source> in a single transaction, or skip it if already landed."""
    sha = file_sha256(path)
    with engine.begin() as conn:
        existing = _existing_batch(conn, source, sha)
        if existing:
            batch_id, rows = existing
            log.info(
                "file already landed, skipping",
                extra={"step": STEP, "source": source, "file": path.name, "batch_id": batch_id},
            )
            return LandedFile(source, path.name, sha, batch_id, rows, already_landed=True)

        batch_id = conn.execute(
            text(
                "insert into ops.source_files (source, file_name, file_sha256, run_id) "
                "values (:source, :file, :sha, :run_id) returning batch_id"
            ),
            {"source": source, "file": path.name, "sha": sha, "run_id": run_id},
        ).scalar_one()

        copy_sql = sql.SQL("copy raw.{table} ({columns}) from stdin").format(
            table=sql.Identifier(source),
            columns=sql.SQL(", ").join(
                sql.Identifier(c) for c in [*config.columns, "_batch_id", "_source_row_number"]
            ),
        )
        rows = 0
        cursor = conn.connection.driver_connection.cursor()
        with cursor.copy(copy_sql) as copy:
            for number, values in read_records(path, config.columns):
                copy.write_row([*values, batch_id, number])
                rows += 1

        conn.execute(
            text("update ops.source_files set row_count = :rows where batch_id = :batch_id"),
            {"rows": rows, "batch_id": batch_id},
        )

    log.info(
        "file landed",
        extra={
            "step": STEP,
            "source": source,
            "file": path.name,
            "batch_id": batch_id,
            "rows": rows,
            "file_sha256": sha,
        },
    )
    return LandedFile(source, path.name, sha, batch_id, rows, already_landed=False)


def extract(
    engine: Engine,
    run_id: str,
    config: PipelineConfig,
    data_dir: Path,
    only: list[str] | None = None,
) -> list[LandedFile]:
    """Land every new file for every source (or only the named ones).

    Records one ``ops.step_metrics`` row per source. rows_in counts records read from
    files not landed before, rows_out the records written to raw; they must be equal.
    """
    sources = config.all_sources()
    unknown = set(only or []) - set(sources)
    if unknown:
        raise ExtractError(f"unknown source(s): {sorted(unknown)}")

    landed: list[LandedFile] = []
    for source, source_config in sources.items():
        if only and source not in only:
            continue
        started = datetime.now(UTC)
        results = [
            land_file(engine, run_id, source, source_config, path)
            for path in find_files(data_dir, source, source_config)
        ]
        new_rows = sum(r.rows for r in results if not r.already_landed)
        landed_rows = _rows_in_raw(
            engine, source, [r.batch_id for r in results if not r.already_landed]
        )
        if landed_rows != new_rows:
            raise ExtractError(
                f"{source}: read {new_rows} records but raw.{source} holds {landed_rows}"
            )
        record_step(
            engine,
            run_id,
            StepMetric(STEP, source, new_rows, landed_rows, started, datetime.now(UTC)),
        )
        landed.extend(results)
    return landed


def _rows_in_raw(engine: Engine, source: str, batch_ids: list[int]) -> int:
    """Count what actually reached raw.<source> for these batches (reconciliation)."""
    if not batch_ids:
        return 0
    query = sql.SQL("select count(*) from raw.{} where _batch_id = any(%s)").format(
        sql.Identifier(source)
    )
    with engine.connect() as conn:
        cursor = conn.connection.driver_connection.cursor()
        return cursor.execute(query, [batch_ids]).fetchone()[0]
