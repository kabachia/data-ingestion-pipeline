import json
import logging

import pytest

from moringa_pipeline.logging_setup import configure_logging, new_run_id, set_run_id


@pytest.fixture(autouse=True)
def _restore_root_logger():
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


def test_json_lines_carry_run_id_and_extra_fields(capsys):
    configure_logging("INFO", "json")
    run_id = new_run_id()

    logging.getLogger("test").info("rows loaded", extra={"step": "extract", "rows": 42})

    record = json.loads(capsys.readouterr().out.strip())
    assert record["msg"] == "rows loaded"
    assert record["run_id"] == run_id
    assert record["step"] == "extract"
    assert record["rows"] == 42
    assert record["level"] == "INFO"


def test_set_run_id_reuses_an_existing_id(capsys):
    configure_logging("INFO", "json")
    set_run_id("airflow-run-123")

    logging.getLogger("test").info("hello")

    assert json.loads(capsys.readouterr().out)["run_id"] == "airflow-run-123"


def test_console_format_is_readable(capsys):
    configure_logging("INFO", "console")
    set_run_id("abc")

    logging.getLogger("test").warning("rejected rows", extra={"rows": 3})

    out = capsys.readouterr().out
    assert out.startswith("WARNING test: rejected rows")
    assert "run_id=abc" in out and "rows=3" in out
