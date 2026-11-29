"""Landing files in the raw layer: complete, unchanged, idempotent and incremental."""

from datetime import date

import pytest
from sqlalchemy import text

from moringa_pipeline.extract import ExtractError, extract
from moringa_pipeline.runs import pipeline_run
from moringa_pipeline.settings import PipelineConfig

pytestmark = pytest.mark.integration

AS_OF = date(2026, 11, 20)

FILES = {
    "leads.csv": (
        "lead_id,email,phone,full_name,program_interest,campaign,source,created_date,updated_at\n"
        "L-1,Rose@Mail.example,0712345678,Rose M, Data Science ,,FB,03/12/2025,"
        "2025-12-03 10:00:00\n"
        "L-2,,+254 700 111222,Ali K,SE,N/A,google,2025-12-04,2025-12-05 09:00:00\n"
    ),
    "applications.csv": (
        "application_id,lead_id,email,program,intake,status,applied_date,decision_date\n"
        "APP-1,L-1,rose@mail.example,Data Science,2026-01,ENROLLED ,2025-12-10,\n"
    ),
    "payments.csv": (
        "transaction_id,student_email,application_id,amount,currency,payment_date,type\n"
        "T-1,ROSE@MAIL.EXAMPLE,APP-1,387.60,usd,2025-12-18,Payment\n"
    ),
    "campaigns.csv": (
        'campaign,channel,month,spend,currency\nFacebook - DS,Facebook,2025-12,"Ksh 50,500",KES\n'
    ),
    "program_fees.csv": "program,effective_from,fee_kes\nData Science,2025-01-01,200000\n",
    "intakes.csv": "intake,start_date\n2026-01,2026-01-12\n",
}


@pytest.fixture
def config():
    def source(pattern, key, header):
        return {"pattern": pattern, "key": key, "columns": header.split("\n")[0].split(",")}

    return PipelineConfig.model_validate(
        {
            "as_of_date": AS_OF,
            "sources": {
                name: source(f"{name}*.csv", [key], FILES[f"{name}.csv"])
                for name, key in [
                    ("leads", "lead_id"),
                    ("applications", "application_id"),
                    ("payments", "transaction_id"),
                    ("campaigns", "campaign"),
                ]
            },
            "reference": {
                "program_fees": source("program_fees*.csv", ["program"], FILES["program_fees.csv"]),
                "intakes": source("intakes*.csv", ["intake"], FILES["intakes.csv"]),
            },
        }
    )


@pytest.fixture
def data_dir(tmp_path):
    for name, content in FILES.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    return tmp_path


@pytest.fixture
def engine(test_engine):
    """The test database with no runs or landed files left over from other tests."""
    with test_engine.begin() as conn:
        conn.execute(text("truncate ops.source_files, ops.pipeline_runs cascade"))
    return test_engine


def _scalar(engine, query, **params):
    with engine.connect() as conn:
        return conn.execute(text(query), params).scalar_one()


def test_extract_lands_every_source_unchanged(engine, config, data_dir):
    with pipeline_run(engine, AS_OF) as run_id:
        landed = extract(engine, run_id, config, data_dir)

    assert {f.source: f.rows for f in landed} == {
        "program_fees": 1,
        "intakes": 1,
        "leads": 2,
        "applications": 1,
        "payments": 1,
        "campaigns": 1,
    }
    with engine.connect() as conn:
        lead = conn.execute(text("select * from raw.leads where lead_id = 'L-1'")).mappings().one()
    # Raw keeps the source exactly: spaces, case, leading zeros, empty strings.
    assert lead["program_interest"] == " Data Science "
    assert lead["email"] == "Rose@Mail.example"
    assert lead["phone"] == "0712345678"
    assert lead["campaign"] == ""
    assert lead["_source_row_number"] == 2
    assert _scalar(engine, "select status from ops.pipeline_runs where run_id = :r", r=run_id) == (
        "success"
    )
    assert (
        _scalar(
            engine,
            "select rows_in || '/' || rows_out from ops.step_metrics "
            "where run_id = :r and step = 'extract' and source = 'leads'",
            r=run_id,
        )
        == "2/2"
    )


def test_rerunning_on_the_same_files_lands_nothing(engine, config, data_dir):
    with pipeline_run(engine, AS_OF) as first:
        extract(engine, first, config, data_dir)
    with pipeline_run(engine, AS_OF) as second:
        landed = extract(engine, second, config, data_dir)

    assert all(f.already_landed for f in landed)
    assert _scalar(engine, "select count(*) from raw.leads") == 2
    assert _scalar(engine, "select count(*) from ops.source_files") == 6
    assert (
        _scalar(engine, "select sum(rows_in) from ops.step_metrics where run_id = :r", r=second)
        == 0
    )


def test_a_new_incremental_file_is_landed_alone(engine, config, data_dir):
    with pipeline_run(engine, AS_OF) as first:
        extract(engine, first, config, data_dir)
    (data_dir / "leads_2026-11-27.csv").write_text(
        FILES["leads.csv"].splitlines()[0]
        + "\nL-3,new@mail.example,0700000003,New P,DS,,Organic,2026-11-27,2026-11-27 08:00:00\n",
        encoding="utf-8",
    )

    with pipeline_run(engine, AS_OF) as second:
        landed = extract(engine, second, config, data_dir, only=["leads"])

    new = [f for f in landed if not f.already_landed]
    assert [(f.file_name, f.rows) for f in new] == [("leads_2026-11-27.csv", 1)]
    assert _scalar(engine, "select count(*) from raw.leads") == 3


def test_header_drift_fails_the_run_and_lands_nothing_from_that_file(engine, config, data_dir):
    (data_dir / "payments.csv").write_text(
        "transaction_id,student_email,amount,currency,payment_date,type\n"
        "T-1,a@x.example,100,KES,2026-01-01,payment\n",
        encoding="utf-8",
    )

    with (
        pytest.raises(ExtractError, match="missing \\['application_id'\\]"),
        pipeline_run(engine, AS_OF) as run_id,
    ):
        extract(engine, run_id, config, data_dir)

    assert _scalar(engine, "select status from ops.pipeline_runs where run_id = :r", r=run_id) == (
        "failed"
    )
    assert _scalar(engine, "select count(*) from ops.source_files where source = 'payments'") == 0
    assert _scalar(engine, "select count(*) from raw.payments") == 0
