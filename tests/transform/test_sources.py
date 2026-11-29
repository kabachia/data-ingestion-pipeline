"""Per-source cleaning: what is kept, how it is normalised, and why rows are rejected."""

from datetime import date
from decimal import Decimal

from moringa_pipeline.transform import sources
from tests.transform.conftest import make_raw, reasons

LEAD = {
    "lead_id": "L-1", "email": "Rose.M+ads@Mail.example", "phone": "0712 345 678",
    "full_name": " Rose  Mwangi ", "program_interest": "SE", "campaign": "FB_Apr_DS",
    "source": "facebook", "created_date": "03/12/2025", "updated_at": "2025-12-03 20:02:52",
}  # fmt: skip


def test_lead_is_normalised(ctx):
    result = sources.leads(make_raw([LEAD]), ctx)

    row = result.clean.iloc[0]
    assert row["identity_key"] == "email:rose.m@mail.example"
    assert row["phone_e164"] == "+254712345678"
    assert row["full_name"] == "Rose Mwangi"
    assert row["program_lineage"] == "software-engineering"
    assert row["campaign_code"] == "facebook-data-science"
    assert row["channel"] == "Facebook" and row["lead_source"] == "Facebook"
    assert row["created_date"] == date(2025, 12, 3)
    assert not row["campaign_unmatched"]
    assert result.rejects.empty


def test_lead_without_email_is_identified_by_phone(ctx):
    result = sources.leads(make_raw([{**LEAD, "email": ""}]), ctx)

    assert result.clean.iloc[0]["identity_key"] == "phone:+254712345678"


def test_lead_without_campaign_takes_its_channel_from_source(ctx):
    rows = [
        {**LEAD, "lead_id": "L-1", "campaign": "N/A", "source": "Referral"},
        {**LEAD, "lead_id": "L-2", "campaign": "Mystery Promo", "source": "IG"},
    ]

    clean = sources.leads(make_raw(rows), ctx).clean

    assert list(clean["channel"]) == ["Referral", "Instagram"]
    assert list(clean["campaign_code"].isna()) == [True, True]
    assert list(clean["campaign_unmatched"]) == [False, True]  # unknown text is flagged


def test_lead_rejects_carry_the_first_failed_rule(ctx):
    rows = [
        {**LEAD, "lead_id": ""},
        {**LEAD, "lead_id": "L-3", "email": "", "phone": "12345"},
        {**LEAD, "lead_id": "L-4", "program_interest": "Blockchain"},
        {**LEAD, "lead_id": "L-5", "source": "Billboard"},
        {**LEAD, "lead_id": "L-6", "created_date": "31/02/2026"},
        {**LEAD, "lead_id": "L-7", "created_date": "2026-12-01"},
        {**LEAD, "lead_id": "L-8"},
        {**LEAD, "lead_id": "L-8"},
    ]

    result = sources.leads(make_raw(rows), ctx)

    assert reasons(result) == {
        2: "MISSING_KEY",
        3: "NO_IDENTITY",
        4: "UNKNOWN_PROGRAM",
        5: "UNKNOWN_SOURCE",
        6: "INVALID_DATE",
        7: "FUTURE_DATE",
        9: "DUPLICATE_KEY",  # the first L-8 is kept
    }
    assert list(result.clean["lead_id"]) == ["L-8"]


APPLICATION = {
    "application_id": "APP-1", "lead_id": "L-1", "email": "ROSE.M@MAIL.EXAMPLE",
    "program": "Software Eng", "intake": "2026-03", "status": "Enrolled ",
    "applied_date": "2026-02-01", "decision_date": "14/02/2026",
}  # fmt: skip


def test_application_status_and_dates_are_normalised(ctx):
    row = sources.applications(make_raw([APPLICATION]), ctx).clean.iloc[0]

    assert row["status"] == "enrolled"
    assert row["identity_key"] == "email:rose.m@mail.example"
    assert row["decision_date"] == date(2026, 2, 14)
    assert row["lead_id"] == "L-1"


def test_application_rejects(ctx):
    rows = [
        {**APPLICATION, "application_id": "APP-2", "intake": "2030-01"},
        {**APPLICATION, "application_id": "APP-3", "status": "Pending"},
        # The seeded future dates: applied a year after the decision.
        {**APPLICATION, "application_id": "APP-4", "applied_date": "2027-02-26",
         "decision_date": "2026-03-06"},
        {**APPLICATION, "application_id": "APP-5", "decision_date": "2026-01-15"},
        {**APPLICATION, "application_id": "APP-6", "status": "Applied", "decision_date": ""},
    ]  # fmt: skip

    result = sources.applications(make_raw(rows), ctx)

    assert reasons(result) == {
        2: "UNKNOWN_INTAKE",
        3: "INVALID_STATUS",
        4: "FUTURE_DATE",
        5: "DECISION_BEFORE_APPLICATION",
    }
    assert result.clean.iloc[0]["decision_date"] is None  # awaiting a decision is allowed


PAYMENT = {
    "transaction_id": "T-1", "student_email": "rose.m@mail.example", "application_id": "APP-1",
    "amount": "387.60", "currency": "usd", "payment_date": "2026-02-20", "type": "Payment",
}  # fmt: skip


def test_usd_payment_is_converted_to_kes(ctx):
    row = sources.payments(make_raw([PAYMENT]), ctx).clean.iloc[0]

    assert row["currency_original"] == "USD"
    assert row["amount_original"] == Decimal("387.60")
    assert row["fx_rate_to_kes"] == Decimal("129")
    assert row["amount_kes"] == Decimal("50000.40")
    assert row["payment_type"] == "payment"


def test_refund_stays_negative_and_wrong_signs_are_rejected(ctx):
    rows = [
        {**PAYMENT, "transaction_id": "T-1", "type": "REFUND", "amount": "-20000",
         "currency": "KES"},
        {**PAYMENT, "transaction_id": "T-2", "type": "refund", "amount": "20000"},
        {**PAYMENT, "transaction_id": "T-3", "type": "payment", "amount": "-5"},
        {**PAYMENT, "transaction_id": "T-4", "amount": "0"},
        {**PAYMENT, "transaction_id": "T-5", "currency": "EUR"},
        {**PAYMENT, "transaction_id": "T-6", "type": "chargeback"},
    ]  # fmt: skip

    result = sources.payments(make_raw(rows), ctx)

    assert result.clean.iloc[0]["amount_kes"] == Decimal("-20000.00")
    assert reasons(result) == {
        3: "AMOUNT_SIGN_MISMATCH",
        4: "AMOUNT_SIGN_MISMATCH",
        5: "INVALID_AMOUNT",
        6: "UNKNOWN_CURRENCY",
        7: "INVALID_PAYMENT_TYPE",
    }


def test_duplicate_transactions(ctx):
    rows = [
        # Identical after normalisation (case, +tag): keep the first, reject the copy.
        {**PAYMENT, "transaction_id": "T-1"},
        {**PAYMENT, "transaction_id": "T-1", "student_email": "ROSE.M+web@MAIL.EXAMPLE",
         "currency": "USD", "type": "payment"},
        # Copies that disagree on the amount: both are quarantined.
        {**PAYMENT, "transaction_id": "T-2", "amount": "100"},
        {**PAYMENT, "transaction_id": "T-2", "amount": "200"},
        # A payment for an unknown application is still a valid payment.
        {**PAYMENT, "transaction_id": "T-3", "application_id": ""},
    ]  # fmt: skip

    result = sources.payments(make_raw(rows), ctx)

    assert reasons(result) == {
        3: "DUPLICATE_TRANSACTION",
        4: "CONFLICTING_TRANSACTION",
        5: "CONFLICTING_TRANSACTION",
    }
    assert list(result.clean["transaction_id"]) == ["T-1", "T-3"]
    assert result.clean.iloc[1]["application_id"] is None


SPEND = {"campaign": "Google - Data Science", "channel": "Google Ads", "month": "2026-05",
         "spend": "Ksh 50,500", "currency": "KES"}  # fmt: skip


def test_campaign_spend_text_and_blank_currency(ctx):
    rows = [
        SPEND,
        {**SPEND, "month": "2026-06", "spend": "$450", "currency": ""},  # currency from symbol
        {**SPEND, "month": "2026-07", "spend": "40000", "currency": "KES"},
    ]

    clean = sources.campaigns(make_raw(rows), ctx).clean

    assert list(clean["campaign_code"]) == ["google-ads-data-science"] * 3
    assert list(clean["spend_original"]) == [Decimal("50500"), Decimal("450"), Decimal("40000")]
    assert list(clean["currency_original"]) == ["KES", "USD", "KES"]
    assert list(clean["spend_kes"]) == [
        Decimal("50500.00"),
        Decimal("58050.00"),
        Decimal("40000.00"),
    ]
    assert clean.iloc[0]["month_start"] == date(2026, 5, 1)


def test_campaign_spend_rejects(ctx):
    rows = [
        {**SPEND, "channel": "Facebook"},
        {**SPEND, "spend": "$450", "currency": "KES"},
        {**SPEND, "spend": "40000", "currency": ""},
        {**SPEND, "month": "May 2026"},
        SPEND,
        SPEND,
    ]

    assert reasons(sources.campaigns(make_raw(rows), ctx)) == {
        2: "UNKNOWN_CAMPAIGN",
        3: "CURRENCY_CONFLICT",
        4: "UNKNOWN_CURRENCY",
        5: "INVALID_MONTH",
        7: "DUPLICATE_KEY",
    }


def test_reference_tables(ctx):
    fees = sources.program_fees(
        make_raw(
            [
                {"program": "Full-Stack Software Engineering", "effective_from": "2026-03-01",
                 "fee_kes": "210000"},
                {"program": "Blockchain", "effective_from": "2026-03-01", "fee_kes": "1"},
            ]
        ),
        ctx,
    )  # fmt: skip
    intakes = sources.intakes(
        make_raw(
            [{"intake": "2026-05", "start_date": "2026-05-11"}, {"intake": "May", "start_date": ""}]
        ),
        ctx,
    )

    assert fees.clean.iloc[0][["program_lineage", "program_name"]].tolist() == [
        "software-engineering",
        "Full-Stack Software Engineering",
    ]
    assert reasons(fees) == {3: "UNKNOWN_PROGRAM"}
    assert intakes.clean.iloc[0]["start_date"] == date(2026, 5, 11)
    assert reasons(intakes) == {3: "INVALID_INTAKE"}


def test_every_row_is_either_clean_or_rejected(ctx):
    rows = [LEAD, {**LEAD, "lead_id": ""}, {**LEAD, "lead_id": "L-9", "source": "?"}]

    result = sources.leads(make_raw(rows), ctx)

    assert len(result.clean) + len(result.rejects) == len(rows)
    assert set(result.clean.columns) == {*sources.STAGING_COLUMNS["leads"], "_source_row_number"}
