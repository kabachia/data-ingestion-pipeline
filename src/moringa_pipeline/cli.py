"""Command-line entry point: ``uv run moringa-pipeline <command>``."""

from __future__ import annotations

import argparse
import logging
import sys

from sqlalchemy import text

from moringa_pipeline.db import get_engine
from moringa_pipeline.logging_setup import configure_logging, new_run_id
from moringa_pipeline.migrations import migrate
from moringa_pipeline.settings import get_settings, load_pipeline_config

log = logging.getLogger("moringa_pipeline.cli")


def cmd_show_config(_: argparse.Namespace) -> int:
    """Print the resolved configuration. The password is masked by SecretStr."""
    settings = get_settings()
    print(settings.model_dump_json(indent=2))
    print(load_pipeline_config().model_dump_json(indent=2))
    return 0


def cmd_check_db(_: argparse.Namespace) -> int:
    """Connect to the warehouse and report the server version."""
    try:
        with get_engine().connect() as conn:
            version = conn.execute(text("select version()")).scalar_one()
    except Exception:
        log.exception("warehouse connection failed")
        return 1
    log.info("warehouse connection ok", extra={"server_version": version})
    return 0


def cmd_migrate(_: argparse.Namespace) -> int:
    """Create or upgrade the warehouse schema."""
    try:
        migrate(get_engine())
    except Exception:
        log.exception("migration failed")
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moringa-pipeline", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show-config", help="print resolved settings").set_defaults(func=cmd_show_config)
    sub.add_parser("check-db", help="test the warehouse connection").set_defaults(func=cmd_check_db)
    sub.add_parser("migrate", help="create or upgrade the warehouse schema").set_defaults(
        func=cmd_migrate
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    new_run_id()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
