"""The whole pipeline on a small fixture with known answers (tests/fixtures/small).

Runs extract -> transform -> load against the test database and checks the final
warehouse tables: person matching, the program SCD2, intake attribution, primary leads,
currency, refunds, unallocated payments, idempotency, incremental changes and rollback.
"""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from moringa_pipeline.extract import extract
from moringa_pipeline.load import LoadError, load
from moringa_pipeline.runs import pipeline_run
from moringa_pipeline.settings import load_pipeline_config
from moringa_pipeline.transform import transform

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
CONFIG = load_pipeline_config(ROOT / "conf" / "pipeline.yaml")
FIXTURE = ROOT / "tests" / "fixtures" / "small"
WAREHOUSE_TABLES = (
    "dw.fct_lead, dw.fct_application, dw.fct_payment, dw.fct_campaign_spend, dw.dim_person, "
    "dw.dim_program, dw.dim_campaign, dw.dim_intake, ref.fx_rate"
)


@pytest.fixture
def engine(clean_engine):
    return clean_engine


@pytest.fixture
def data_dir(tmp_path):
    for csv in FIXTURE.glob("*.csv"):
        shutil.copy(csv, tmp_path)
    return tmp_path


def run_pipeline(engine, data_dir):
    with pipeline_run(engine, CONFIG.as_of_date) as run_id:
        extract(engine, run_id, CONFIG, data_dir)
        transform(engine, run_id, CONFIG)
        return {r.name: r for r in load(engine, run_id, CONFIG)}


def rows(engine, query, **params):
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(query), params)]


def table_counts(engine):
    return rows(
        engine,
        "select (select count(*) from dw.fct_lead), (select count(*) from dw.fct_application), "
        "(select count(*) from dw.fct_payment), (select count(*) from dw.fct_campaign_spend), "
        "(select count(*) from dw.dim_person), (select count(*) from dw.dim_program), "
        "(select count(*) from dw.dim_campaign)",
    )[0]


def test_final_tables_hold_the_expected_rows(engine, data_dir):
    run_pipeline(engine, data_dir)

    # 5 leads (L-6 rejected), 3 applications (APP-4 rejected), 4 payments (T-1 copy
    # rejected), 3 spend rows; 5 people; 5 program versions; 12 campaigns: 2 paid, 1 named
    # and one "(no campaign)" placeholder for each of the 9 channels.
    assert table_counts(engine) == (5, 3, 4, 3, 5, 5, 12)


def test_one_person_across_email_spellings_and_phone_fallback(engine, data_dir):
    run_pipeline(engine, data_dir)

    people = rows(
        engine,
        "select l.lead_id, p.identity_key, l.is_primary from dw.fct_lead l "
        "join dw.dim_person p using (person_key) order by l.lead_id",
    )
    assert people == [
        ("L-1", "email:rose@x.example", False),
        ("L-2", "email:rose@x.example", True),  # most recently updated of Rose's leads
        ("L-3", "email:rose@x.example", False),  # no email; matched on Rose's phone
        ("L-4", "phone:+254722000004", True),
        ("L-5", "email:grace@x.example", True),
    ]
    assert rows(
        engine,
        "select full_name, phone_e164 from dw.dim_person "
        "where identity_key = 'email:rose@x.example'",
    ) == [("Rose Achieng", "+254711000001")]


def test_program_version_and_intake_follow_the_lead_dates(engine, data_dir):
    run_pipeline(engine, data_dir)

    leads = rows(
        engine,
        "select l.lead_id, pr.program_lineage, pr.program_name, pr.fee_kes, i.intake_code "
        "from dw.fct_lead l join dw.dim_program pr using (program_key) "
        "join dw.dim_intake i using (intake_key) order by l.lead_id",
    )
    assert leads == [
        # Created 2025-12-29: before the rename; 14 days before the 2026-01 intake (boundary).
        ("L-1", "software-engineering", "Software Engineering", Decimal("200000.00"), "2026-01"),
        # Created after the 2026-03-01 rename: new name and fee, same lineage.
        ("L-2", "software-engineering", "Full-Stack Software Engineering", Decimal("210000.00"),
         "2026-05"),
        ("L-3", "software-engineering", "Software Engineering", Decimal("200000.00"), "2026-03"),
        ("L-4", "data-science", "Data Science", Decimal("200000.00"), "2026-03"),
        ("L-5", "ui-ux-design", "UI/UX Design", Decimal("150000.00"), "2026-03"),
    ]  # fmt: skip


def test_campaigns_and_channels(engine, data_dir):
    run_pipeline(engine, data_dir)

    assert rows(
        engine,
        "select l.lead_id, c.campaign_code, c.channel, c.is_placeholder from dw.fct_lead l "
        "join dw.dim_campaign c using (campaign_key) order by l.lead_id",
    ) == [
        ("L-1", "facebook-software-engineering", "Facebook", False),
        ("L-2", "facebook-software-engineering", "Facebook", False),
        ("L-3", "none-whatsapp", "WhatsApp", True),
        ("L-4", "none-organic", "Organic", True),
        ("L-5", "career-fair-uon", "Events", False),
    ]
    assert rows(
        engine,
        "select c.campaign_code, s.month_start::text, s.currency_original, s.spend_kes::text "
        "from dw.fct_campaign_spend s join dw.dim_campaign c using (campaign_key) order by 1, 2",
    ) == [
        ("facebook-software-engineering", "2025-12-01", "KES", "30000.00"),
        ("facebook-software-engineering", "2026-03-01", "USD", "38700.00"),
        ("google-ads-data-science", "2026-03-01", "KES", "40000.00"),
    ]


def test_payments_in_kes_with_refunds_and_unallocated(engine, data_dir):
    run_pipeline(engine, data_dir)

    assert rows(
        engine,
        "select transaction_id, payment_type, amount_kes::text, has_matching_application, "
        "i.intake_code from dw.fct_payment left join dw.dim_intake i using (intake_key) "
        "order by 1",
    ) == [
        ("T-1", "payment", "105000.00", True, "2026-05"),
        ("T-2", "payment", "104999.55", True, "2026-05"),  # 813.95 USD x 129
        ("T-3", "refund", "-20000.00", True, "2026-05"),
        ("T-4", "payment", "50000.00", False, None),  # unknown student: no intake
    ]
    assert rows(
        engine,
        "select application_id, has_matching_lead, status, is_admitted from dw.fct_application "
        "order by 1",
    ) == [("APP-1", True, "enrolled", True), ("APP-2", True, "admitted", True),
          ("APP-3", False, "rejected", False)]  # fmt: skip


def test_running_twice_changes_nothing(engine, data_dir):
    run_pipeline(engine, data_dir)
    before = table_counts(engine)

    second = run_pipeline(engine, data_dir)

    assert table_counts(engine) == before
    assert all(r.inserted == 0 and r.updated == 0 for r in second.values())


def test_incremental_file_updates_changed_rows_and_derived_flags(engine, data_dir):
    run_pipeline(engine, data_dir)
    # A later Salesforce extract: L-1 was updated after L-2 (so it becomes Rose's primary
    # lead), and a new lead L-7 arrives.
    header = (FIXTURE / "leads.csv").read_text().splitlines()[0]
    (data_dir / "leads_2026-11-27.csv").write_text(
        header + "\n"
        "L-1,rose@x.example,0711000001,Rose A,Data Science,FB_Dec_SE,FB,2025-12-29,"
        "2026-11-27 09:00:00\n"
        "L-7,new@x.example,0755000007,New D,Cybersecurity,,Referral,2026-11-19,"
        "2026-11-19 10:00:00\n"
    )

    result = run_pipeline(engine, data_dir)

    assert (result["60_fct_lead"].inserted, result["60_fct_lead"].updated) == (1, 2)
    assert rows(
        engine,
        "select lead_id, is_primary, pr.program_lineage from dw.fct_lead "
        "join dw.dim_program pr using (program_key) where lead_id in ('L-1', 'L-2', 'L-7') "
        "order by 1",
    ) == [("L-1", True, "data-science"), ("L-2", False, "software-engineering"),
          ("L-7", True, "cybersecurity")]  # fmt: skip
    # L-7 is created too late for any intake in the fixture.
    assert rows(engine, "select intake_key from dw.fct_lead where lead_id = 'L-7'") == [(None,)]


def test_a_row_without_its_dimension_fails_the_whole_load(engine, data_dir):
    run_pipeline(engine, data_dir)
    before = table_counts(engine)
    # A staging application whose intake is not in dim_intake (as if a cleaning rule had
    # let it through) cannot find its dimension, so the whole load must roll back.
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into staging.applications select application_id || '-X', lead_id, "
                "identity_key, email_normalised, program_lineage, '2030-01', status, "
                "applied_date, decision_date, _batch_id, _source_row_number + 100, _row_hash, "
                "_run_id from staging.applications where application_id = 'APP-1'"
            )
        )

    with (
        pytest.raises(LoadError, match="70_fct_application"),
        pipeline_run(engine, CONFIG.as_of_date) as run_id,
    ):
        load(engine, run_id, CONFIG)

    assert table_counts(engine) == before
    # Nothing is marked as loaded by the failed run, and the run itself is marked failed.
    assert rows(
        engine, "select count(*) from ops.source_files where loaded_run_id = :r", r=run_id
    ) == [(0,)]
    assert rows(engine, "select status from ops.pipeline_runs where run_id = :r", r=run_id) == [
        ("failed",)
    ]
