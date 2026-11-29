"""Transform end to end: raw batches -> staging + ops.rejects, reconciled and re-runnable."""

from pathlib import Path

import pytest
from sqlalchemy import text

from moringa_pipeline.extract import extract
from moringa_pipeline.runs import pipeline_run
from moringa_pipeline.settings import load_pipeline_config
from moringa_pipeline.transform import transform

pytestmark = pytest.mark.integration

CONFIG = load_pipeline_config(Path(__file__).resolve().parents[2] / "conf" / "pipeline.yaml")

FILES = {
    "program_fees.csv": "program,effective_from,fee_kes\nData Science,2025-01-01,200000\n",
    "intakes.csv": "intake,start_date\n2026-01,2026-01-12\n2026-03,2026-03-09\n",
    "leads.csv": (
        "lead_id,email,phone,full_name,program_interest,campaign,source,created_date,updated_at\n"
        "L-1,Rose@Mail.example,0712345678,Rose M,DS,FB_Dec_DS,FB,03/12/2025,2025-12-03 10:00:00\n"
        "L-2,,+254 700 111222,Ali K,SE,N/A,google,2025-12-04,2025-12-05 09:00:00\n"
        "L-3,x@mail.example,0700,Bad Program,Blockchain,,Organic,2025-12-04,2025-12-05 09:00:00\n"
    ),
    "applications.csv": (
        "application_id,lead_id,email,program,intake,status,applied_date,decision_date\n"
        "APP-1,L-1,rose@mail.example,Data Science,2026-01,ENROLLED ,2025-12-10,2025-12-20\n"
        "APP-2,,ali@mail.example,SE,2026-03,Applied,2027-02-01,\n"
    ),
    "payments.csv": (
        "transaction_id,student_email,application_id,amount,currency,payment_date,type\n"
        "T-1,ROSE@MAIL.EXAMPLE,APP-1,387.60,usd,2025-12-18,Payment\n"
        "T-1,rose+web@mail.example,APP-1,387.60,USD,2025-12-18,payment\n"
        "T-2,rose@mail.example,APP-1,-20000,KES,2026-01-05,Refund\n"
    ),
    "campaigns.csv": (
        "campaign,channel,month,spend,currency\n"
        'Facebook - Data Science,Facebook,2025-12,"Ksh 50,500",\n'
        "Facebook - Data Science,Facebook,2026-01,$450,\n"
    ),
}


@pytest.fixture
def engine(test_engine):
    with test_engine.begin() as conn:
        conn.execute(text("truncate ops.source_files, ops.pipeline_runs cascade"))
    return test_engine


@pytest.fixture
def data_dir(tmp_path):
    for name, content in FILES.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    return tmp_path


def _run(engine, data_dir, **kwargs):
    with pipeline_run(engine, CONFIG.as_of_date) as run_id:
        extract(engine, run_id, CONFIG, data_dir)
        metrics = transform(engine, run_id, CONFIG, **kwargs)
    return run_id, {m.source: (m.rows_in, m.rows_out, m.rows_rejected) for m in metrics}


def _rows(engine, query):
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(query))]


def test_rows_are_cleaned_or_quarantined_and_reconciled(engine, data_dir):
    run_id, metrics = _run(engine, data_dir)

    assert metrics == {
        "program_fees": (1, 1, 0),
        "intakes": (2, 2, 0),
        "leads": (3, 2, 1),
        "applications": (2, 1, 1),
        "payments": (3, 2, 1),
        "campaigns": (2, 2, 0),
    }
    assert _rows(engine, "select lead_id, identity_key, channel from staging.leads order by 1") == [
        ("L-1", "email:rose@mail.example", "Facebook"),
        ("L-2", "phone:+254700111222", "Google Ads"),
    ]
    rejects = _rows(
        engine,
        "select source, source_row_number, reason_code, raw_record ->> 'program_interest', "
        "raw_record ->> 'applied_date' from ops.rejects order by source, source_row_number",
    )
    assert rejects == [
        ("applications", 3, "FUTURE_DATE", None, "2027-02-01"),
        ("leads", 4, "UNKNOWN_PROGRAM", "Blockchain", None),
        ("payments", 3, "DUPLICATE_TRANSACTION", None, None),
    ]
    assert _rows(
        engine, "select amount_kes::text from staging.payments order by transaction_id"
    ) == [("50000.40",), ("-20000.00",)]
    assert _rows(
        engine, "select currency_original, spend_kes::text from staging.campaigns order by 1"
    ) == [("KES", "50500.00"), ("USD", "58050.00")]


def test_rerun_finds_nothing_to_transform(engine, data_dir):
    _run(engine, data_dir)
    _, metrics = _run(engine, data_dir)

    assert set(metrics.values()) == {(0, 0, 0)}
    assert _rows(engine, "select count(*) from staging.leads") == [(2,)]


def test_full_refresh_rebuilds_without_duplicating(engine, data_dir):
    _run(engine, data_dir)
    _, metrics = _run(engine, data_dir, full_refresh=True)

    assert metrics["leads"] == (3, 2, 1)
    assert _rows(engine, "select count(*) from staging.leads") == [(2,)]
    assert _rows(engine, "select count(*) from ops.rejects") == [(3,)]


def test_incremental_file_is_the_only_batch_transformed(engine, data_dir):
    _run(engine, data_dir)
    (data_dir / "leads_2026-11-27.csv").write_text(
        FILES["leads.csv"].splitlines()[0]
        + "\nL-9,new@mail.example,0711000009,New P,DS,,Organic,2026-11-19,2026-11-19 08:00:00\n",
        encoding="utf-8",
    )

    _, metrics = _run(engine, data_dir)

    assert metrics["leads"] == (1, 1, 0)
    assert _rows(engine, "select count(*) from staging.leads") == [(3,)]
