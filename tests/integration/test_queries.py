"""The five analytical queries on the small fixture, against answers worked out by hand.

Fixture recap (tests/fixtures/small/README.md):
  Rose  leads L-1 (2025-12-29), L-3 (2026-01-05, phone only), L-2 (2026-03-02, primary,
        Facebook campaign); APP-1 Full-Stack SE, 2026-05 intake, enrolled, applied 2026-03-10;
        paid 105,000 KES (2026-03-25) + 813.95 USD (2026-04-25), refunded 20,000.
  Ali   lead L-4 (phone only, Organic), no application.
  Grace lead L-5 (2026-02-10, Career Fair); APP-2 UI/UX, 2026-03, admitted, applied 02-15.
  Ali B no lead; APP-3 Data Science, 2026-03, rejected.
  A stranger paid 50,000 KES with no application (unallocated).
"""

import shutil
from decimal import Decimal

import pytest
from tests.integration.test_pipeline import FIXTURE, run_pipeline

from moringa_pipeline.queries import resolve, run_query

pytestmark = pytest.mark.integration

D = Decimal


@pytest.fixture(scope="module")
def loaded(test_engine, tmp_path_factory):
    from tests.conftest import reset_data

    reset_data(test_engine)
    data_dir = tmp_path_factory.mktemp("fixture")
    for csv in FIXTURE.glob("*.csv"):
        shutil.copy(csv, data_dir)
    run_pipeline(test_engine, data_dir)
    yield test_engine
    reset_data(test_engine)


def records(engine, name):
    df = run_query(engine, name)
    return [tuple(None if v is None else v for v in row) for row in df.itertuples(index=False)]


def test_q1_funnel(loaded):
    assert records(loaded, "q1") == [
        # intake, program, leads, applications, admitted, paid, then the four step rates (%)
        ("2026-03", "Data Science", 1, 1, 0, 0, D("100.0"), D("0.0"), None, D("0.0")),
        ("2026-03", "UI/UX Design", 1, 1, 1, 0, D("100.0"), D("100.0"), D("0.0"), D("0.0")),
        ("2026-03", "(all programs)", 2, 2, 1, 0, D("100.0"), D("50.0"), D("0.0"), D("0.0")),
        # Rose counts once, under her primary lead's intake, as one paying student.
        ("2026-05", "Full-Stack Software Engineering", 1, 1, 1, 1,
         D("100.0"), D("100.0"), D("100.0"), D("100.0")),
        ("2026-05", "(all programs)", 1, 1, 1, 1, D("100.0"), D("100.0"), D("100.0"), D("100.0")),
    ]  # fmt: skip


def test_q2_marketing_cost(loaded):
    assert records(loaded, "q2") == [
        # channel, month, spend, complete, leads, enrolled, CPL, CPE, CPL 3m, CPE 3m
        ("Facebook", "2025-12", D("30000.00"), True, 0, 0, None, None, None, None),
        # $300 x 129; Rose's primary lead (March) is the only paid-channel lead and enrolled.
        # December is outside March's 3-month window (January to March).
        ("Facebook", "2026-03", D("38700.00"), True, 1, 1,
         D("38700.00"), D("38700.00"), D("38700.00"), D("38700.00")),
        # Google reported nothing for December: unknown spend, not zero.
        ("Google Ads", "2025-12", None, False, 0, 0, None, None, None, None),
        ("Google Ads", "2026-03", D("40000.00"), True, 0, 0, None, None, None, None),
    ]  # fmt: skip


def test_q3_revenue(loaded):
    assert records(loaded, "q3") == [
        # intake, enrolled, expected, collected (enrolled), outstanding, rate %, retained
        # (withdrawn), collected total, refunds, admitted unpaid fees, cumulative
        ("2026-03", 0, D("0"), D("0"), D("0"), None, D("0"), D("0"), D("0"), D("150000.00"),
         D("0")),
        # Full-Stack fee after the rename: 210,000. Net 105,000 + 104,999.55 - 20,000.
        ("2026-05", 1, D("210000.00"), D("189999.55"), D("20000.45"), D("90.5"), D("0"),
         D("189999.55"), D("20000.00"), D("0"), D("189999.55")),
        ("(unallocated)", None, None, None, None, None, None, D("50000.00"), D("0"), None, None),
    ]  # fmt: skip


def test_q4_time_to_convert(loaded):
    assert records(loaded, "q4") == [
        # program, applicants, then people / median / p90 for lead->application,
        # application->payment and lead->payment
        ("Data Science", 1, 0, None, None, 0, None, None, 0, None, None),  # no lead, no payment
        # Rose: first lead 2025-12-29 (her earliest duplicate), applied 2026-03-10 (71 days),
        # first payment 2026-03-25 (15 days; the refund is not a payment).
        ("Full-Stack Software Engineering", 1, 1, D("71.0"), D("71.0"), 1, D("15.0"), D("15.0"),
         1, D("86.0"), D("86.0")),
        ("UI/UX Design", 1, 1, D("5.0"), D("5.0"), 0, None, None, 0, None, None),
    ]  # fmt: skip


def test_q5_duplicate_leads_keeps_the_latest(loaded):
    result = run_query(loaded, "q5")

    # rose@x.example and Rose+promo@X.example are one address; L-3 has no email at all.
    assert result[["email_normalised", "lead_id", "keep"]].values.tolist() == [
        ["rose@x.example", "L-2", True],
        ["rose@x.example", "L-1", False],
    ]


def test_short_and_full_names():
    assert resolve("q3") == resolve("q3_revenue") == "q3_revenue"
    with pytest.raises(KeyError, match="unknown query"):
        resolve("q9")
