"""Command-line entry point: ``uv run moringa-pipeline <command>``."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from moringa_pipeline.alerts import send_alert
from moringa_pipeline.db import get_engine
from moringa_pipeline.extract import extract
from moringa_pipeline.load import load
from moringa_pipeline.logging_setup import configure_logging, new_run_id, set_run_id
from moringa_pipeline.migrations import migrate
from moringa_pipeline.quality import DataQualityError, failed_run_details, run_checks
from moringa_pipeline.queries import available, run_query
from moringa_pipeline.runs import ensure_open, finish_run, open_run, pipeline_run, record_error
from moringa_pipeline.scale import scale_extracts
from moringa_pipeline.settings import get_settings, load_pipeline_config
from moringa_pipeline.transform import transform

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


def _run_step(args: argparse.Namespace, name: str, step) -> int:
    """Run one pipeline step.

    Without --run-id the command is a whole run: it opens one, marks it success or failed,
    and alerts on failure. With --run-id it is one step of a run an orchestrator opened: a
    failure is noted on the run, which stays open so the orchestrator can retry the step,
    and the orchestrator's finish-run step alerts once, after the last retry.
    """
    config = load_pipeline_config()
    engine = get_engine()
    run_id = args.run_id
    try:
        if run_id:
            ensure_open(engine, run_id)
            step(engine, run_id, config)
        else:
            with pipeline_run(engine, config.as_of_date) as run_id:
                step(engine, run_id, config)
    except Exception as exc:
        log.exception(f"{name} failed")
        if args.run_id:
            record_error(engine, args.run_id, f"{name}: {type(exc).__name__}: {exc}")
        else:
            failed_checks = exc.failed if isinstance(exc, DataQualityError) else None
            send_alert(f"Moringa pipeline: {name} failed", run_id, str(exc), failed_checks)
        return 1
    return 0


def cmd_start_run(args: argparse.Namespace) -> int:
    """Open a run whose ID the orchestrator chose (idempotent)."""
    config = load_pipeline_config()
    open_run(get_engine(), args.run_id, config.as_of_date, args.orchestrator_run_id or args.run_id)
    return 0


def cmd_finish_run(args: argparse.Namespace) -> int:
    """Close an orchestrated run; a failed run sends the alert."""
    config = load_pipeline_config()
    engine = get_engine()
    if args.status == "failed":
        # A step that never started leaves no run row: create it so the failure is recorded.
        with engine.begin() as conn:
            conn.execute(
                text(
                    "insert into ops.pipeline_runs (run_id, orchestrator_run_id, as_of_date) "
                    "values (:r, :r, :d) on conflict (run_id) do nothing"
                ),
                {"r": args.run_id, "d": config.as_of_date},
            )
    set_run_id(args.run_id)
    finish_run(engine, args.run_id, args.status, args.error)
    if args.status == "failed":
        error, failed_checks = failed_run_details(engine, args.run_id)
        send_alert("Moringa pipeline run failed", args.run_id, error, failed_checks)
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    """Land new source files in the raw schema."""
    data_dir = get_settings().data_dir
    return _run_step(args, "extract", lambda e, r, c: extract(e, r, c, data_dir, args.source))


def cmd_transform(args: argparse.Namespace) -> int:
    """Clean landed batches into staging; quarantine failed rows in ops.rejects."""
    return _run_step(
        args,
        "transform",
        lambda e, r, c: transform(e, r, c, args.source, full_refresh=args.full_refresh),
    )


def cmd_load(args: argparse.Namespace) -> int:
    """Upsert the star schema from staging."""
    return _run_step(args, "load", load)


def cmd_check(args: argparse.Namespace) -> int:
    """Run the data-quality checks; a failed critical check fails the run and alerts."""
    return _run_step(args, "check", run_checks)


def cmd_run(args: argparse.Namespace) -> int:
    """Extract, transform, load and check as one run."""
    data_dir = get_settings().data_dir

    def all_steps(engine, run_id, config):
        extract(engine, run_id, config, data_dir)
        transform(engine, run_id, config, full_refresh=args.full_refresh)
        load(engine, run_id, config)
        run_checks(engine, run_id, config)

    return _run_step(args, "run", all_steps)


def cmd_query(args: argparse.Namespace) -> int:
    """Print one of the analytical queries' results (read-only; not a pipeline run)."""
    if not args.name:
        print("\n".join(available()))
        return 0
    try:
        result = run_query(get_engine(), args.name)
    except KeyError as exc:
        print(exc.args[0], file=sys.stderr)
        return 2
    with pd.option_context("display.max_rows", args.limit, "display.width", 250,
                           "display.max_columns", None):  # fmt: skip
        print(result.to_string(index=False, max_rows=args.limit))
    return 0


def cmd_scale_data(args: argparse.Namespace) -> int:
    """Write a multiplied copy of the source extracts for performance tests."""
    written = scale_extracts(get_settings().data_dir, args.out, args.factor)
    for source, rows in written.items():
        log.info("file written", extra={"source": source, "rows": rows, "out": str(args.out)})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moringa-pipeline", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show-config", help="print resolved settings").set_defaults(func=cmd_show_config)
    sub.add_parser("check-db", help="test the warehouse connection").set_defaults(func=cmd_check_db)
    sub.add_parser("migrate", help="create or upgrade the warehouse schema").set_defaults(
        func=cmd_migrate
    )
    p_start = sub.add_parser("start-run", help="open a run with an orchestrator's ID")
    p_start.add_argument("--run-id", required=True)
    p_start.add_argument("--orchestrator-run-id", help="defaults to --run-id")
    p_start.set_defaults(func=cmd_start_run)

    p_finish = sub.add_parser("finish-run", help="close an orchestrated run (failed: alert)")
    p_finish.add_argument("--run-id", required=True)
    p_finish.add_argument("--status", required=True, choices=["success", "failed"])
    p_finish.add_argument("--error", help="error to record (default: the one a step noted)")
    p_finish.set_defaults(func=cmd_finish_run)

    p_extract = sub.add_parser("extract", help="land new source files in the raw schema")
    p_extract.add_argument("--run-id", help="add to an open run instead of starting one")
    p_extract.add_argument(
        "--source", action="append", help="only this source (repeatable); default: all"
    )
    p_extract.set_defaults(func=cmd_extract)

    p_transform = sub.add_parser("transform", help="clean landed batches into staging")
    p_transform.add_argument("--run-id", help="add to an open run instead of starting one")
    p_transform.add_argument(
        "--source", action="append", help="only this source (repeatable); default: all"
    )
    p_transform.add_argument(
        "--full-refresh", action="store_true", help="re-transform every batch, not only new ones"
    )
    p_transform.set_defaults(func=cmd_transform)

    p_load = sub.add_parser("load", help="upsert the star schema from staging")
    p_load.add_argument("--run-id", help="add to an open run instead of starting one")
    p_load.set_defaults(func=cmd_load)

    p_check = sub.add_parser("check", help="run the data-quality checks")
    p_check.add_argument("--run-id", help="add to an open run instead of starting one")
    p_check.set_defaults(func=cmd_check)

    p_query = sub.add_parser("query", help="print an analytical query's results (q1 ... q5)")
    p_query.add_argument("name", nargs="?", help="e.g. q1 or q1_funnel; omit to list them")
    p_query.add_argument("--limit", type=int, default=60, help="rows to print (default 60)")
    p_query.set_defaults(func=cmd_query)

    p_scale = sub.add_parser("scale-data", help="write N copies of the extracts (perf tests)")
    p_scale.add_argument("--factor", type=int, default=50)
    p_scale.add_argument("--out", type=Path, default=Path("data/scaled"))
    p_scale.set_defaults(func=cmd_scale_data)

    p_run = sub.add_parser("run", help="extract, transform, load and check as one run")
    p_run.add_argument("--run-id", help="add to an open run instead of starting one")
    p_run.add_argument(
        "--full-refresh", action="store_true", help="re-transform every batch, not only new ones"
    )
    p_run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    new_run_id()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
