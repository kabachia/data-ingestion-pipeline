"""Apply the SQL files in ``sql/migrations`` to the warehouse, in order, exactly once each.

Files are named ``V<number>__<description>.sql`` and applied in number order. Each one runs
in its own transaction together with its row in ``ops.schema_migrations``, so a failing
file leaves no partial changes and is retried on the next run.

An applied file must never change: its SHA-256 checksum is stored, and a mismatch stops the
run. To change the schema, add a new file.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from importlib import resources

from sqlalchemy import Connection, Engine, text

log = logging.getLogger(__name__)

_FILENAME = re.compile(r"^V(\d{3,})__([a-z0-9_]+)\.sql$")

_BOOTSTRAP = """
create schema if not exists ops;
create table if not exists ops.schema_migrations (
    version     integer primary key,
    filename    text not null,
    checksum    text not null,
    applied_at  timestamptz not null default now()
);
"""


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    filename: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def discover() -> list[Migration]:
    """Read the migration files shipped inside the package, sorted by version."""
    folder = resources.files("moringa_pipeline") / "sql" / "migrations"
    migrations = []
    for entry in folder.iterdir():
        if not entry.name.endswith(".sql"):
            continue
        match = _FILENAME.match(entry.name)
        if not match:
            raise MigrationError(f"badly named migration file: {entry.name}")
        migrations.append(Migration(int(match[1]), entry.name, entry.read_text(encoding="utf-8")))
    migrations.sort(key=lambda m: m.version)
    versions = [m.version for m in migrations]
    if len(versions) != len(set(versions)):
        raise MigrationError(f"duplicate migration versions: {versions}")
    return migrations


def _run_script(conn: Connection, sql: str) -> None:
    # Send the whole file through the driver with no parameters, so psycopg runs every
    # statement and does not treat ":" or "%" in the SQL as placeholders.
    conn.connection.driver_connection.execute(sql)


def _applied(conn: Connection) -> dict[int, str]:
    rows = conn.execute(text("select version, checksum from ops.schema_migrations"))
    return {version: checksum for version, checksum in rows}


def migrate(engine: Engine) -> list[str]:
    """Apply pending migrations and return the file names applied in this call."""
    with engine.begin() as conn:
        _run_script(conn, _BOOTSTRAP)
        applied = _applied(conn)

    known = {m.version for m in discover()}
    newer = sorted(set(applied) - known)
    if newer:
        # Expected after a rollback to an older release: migrations are written to be
        # backward compatible, so older code keeps working (README, "Release and rollback").
        log.warning(
            "database has migrations this code does not know",
            extra={"step": "migrate", "unknown_versions": newer},
        )
    done: list[str] = []
    for migration in discover():
        if migration.version in applied:
            if applied[migration.version] != migration.checksum:
                raise MigrationError(
                    f"{migration.filename} changed after it was applied; "
                    "add a new migration instead"
                )
            continue
        with engine.begin() as conn:
            _run_script(conn, migration.sql)
            conn.execute(
                text(
                    "insert into ops.schema_migrations (version, filename, checksum) "
                    "values (:v, :f, :c)"
                ),
                {"v": migration.version, "f": migration.filename, "c": migration.checksum},
            )
        log.info("migration applied", extra={"step": "migrate", "migration": migration.filename})
        done.append(migration.filename)

    log.info(
        "schema up to date",
        extra={"step": "migrate", "applied_now": len(done), "total": len(discover())},
    )
    return done
