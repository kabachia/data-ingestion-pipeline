"""The dashboard marts give the same answers as the analytical queries, and stay current.

The dashboard reads mart.*, while the documented definitions live in sql/queries. If the two
drifted apart, the dashboard and the docs would disagree, so they are compared here.
"""

import shutil
from pathlib import Path

import pytest
from tests.integration.test_pipeline import FIXTURE, rows, run_pipeline

from moringa_pipeline.queries import run_query

pytestmark = pytest.mark.integration

MART_FUNNEL = (
    Path(__file__).resolve().parents[2] / "docs" / "perf" / "q1_from_mart.sql"
).read_text()


@pytest.fixture
def loaded(clean_engine, tmp_path):
    for csv in FIXTURE.glob("*.csv"):
        shutil.copy(csv, tmp_path)
    run_pipeline(clean_engine, tmp_path)
    return clean_engine, tmp_path


def mart_funnel(engine):
    with engine.connect() as conn:
        cursor = conn.connection.driver_connection.cursor()
        return [tuple(r) for r in cursor.execute(MART_FUNNEL).fetchall()]


def test_mart_funnel_matches_q1(loaded):
    engine, _ = loaded

    assert mart_funnel(engine) == [
        tuple(r) for r in run_query(engine, "q1").itertuples(index=False)
    ]


def test_mart_revenue_matches_q3(loaded):
    engine, _ = loaded
    q3 = run_query(engine, "q3").set_index("intake_code")

    by_intake = rows(
        engine,
        "select i.intake_code, sum(fees_kes) filter (where status = 'enrolled'), "
        "sum(net_kes) filter (where status = 'enrolled'), sum(outstanding_kes), sum(net_kes), "
        "sum(refunds_kes) from mart.revenue r join dw.dim_intake i using (intake_key) "
        "group by i.intake_code order by 1",
    )
    for intake, expected, collected, outstanding, total, refunds in by_intake:
        row = q3.loc[intake]
        assert (expected or 0) == row["expected_fees_kes"]
        assert (collected or 0) == row["collected_enrolled_kes"]
        assert outstanding == row["outstanding_kes"]
        assert (total, refunds) == (row["collected_total_kes"], row["refunds_kes"])
    # Unallocated money is in the daily collections mart, with no intake.
    assert rows(
        engine, "select sum(amount_kes) from mart.collections_daily where intake_key is null"
    ) == [(q3.loc["(unallocated)", "collected_total_kes"],)]


def test_marts_are_refreshed_by_every_load(loaded):
    engine, data_dir = loaded
    before = rows(engine, "select sum(leads) from mart.funnel")[0][0]
    header = (FIXTURE / "leads.csv").read_text().splitlines()[0]
    (data_dir / "leads_2026-11-27.csv").write_text(
        header + "\nL-7,new@x.example,0755000007,New D,Cybersecurity,,Referral,2026-02-20,"
        "2026-02-20 10:00:00\n"
    )

    run_pipeline(engine, data_dir)

    assert rows(engine, "select sum(leads) from mart.funnel")[0][0] == before + 1
