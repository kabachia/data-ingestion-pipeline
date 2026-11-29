"""Value-level normalisation, with the formats actually found in the source files."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from moringa_pipeline.transform.normalise import (
    clean_text,
    normalise_currency,
    normalise_email,
    normalise_phone,
    parse_amount,
    parse_date,
    parse_money_text,
    parse_month,
    parse_timestamp,
    slug,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("rose.mwangi96@mailbox.example", "rose.mwangi96@mailbox.example"),
        ("HASSAN.MUGO1@WEBMAIL.EXAMPLE", "hassan.mugo1@webmail.example"),
        ("  grace@inbox.example ", "grace@inbox.example"),
        ("rose.omondi+promo@mailbox.example", "rose.omondi@mailbox.example"),
        ("ULE.KIMANI7+web@MAILBOX.example", "ule.kimani7@mailbox.example"),
        ("", None),
        ("   ", None),
        (None, None),
        ("not-an-email", None),
        ("two@@signs.example", None),
        ("+tagonly@mailbox.example", None),
    ],
)
def test_normalise_email(raw, expected):
    assert normalise_email(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["0712345678", "+254 712 345678", "254712345678", "+254712345678", "0712 345 678",
     "0712-345-678", "712345678"],
)  # fmt: skip
def test_every_phone_format_in_the_data_becomes_e164(raw):
    assert normalise_phone(raw) == "+254712345678"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0110123456", "+254110123456"),  # newer 01xx prefix
        ("254100123456", "+254100123456"),
        ("0812345678", None),  # not a Kenyan mobile prefix
        ("12345", None),
        ("", None),
        (None, None),
    ],
)
def test_normalise_phone_edge_cases(raw, expected):
    assert normalise_phone(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-03-07", date(2026, 3, 7)),
        ("07/03/2026", date(2026, 3, 7)),  # day first
        ("23/02/2026", date(2026, 2, 23)),
        ("07-03-2026", date(2026, 3, 7)),
        ("12-21-2025", date(2025, 12, 21)),  # second part > 12: month first
        ("5 Aug 2026", date(2026, 8, 5)),
        ("12 March 2026", date(2026, 3, 12)),
        (" 2026-03-07 ", date(2026, 3, 7)),
        ("31/02/2026", None),  # impossible date
        ("2026-13-01", None),
        ("13-13-2026", None),
        ("yesterday", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_parse_timestamp_and_month():
    assert parse_timestamp("2025-12-03 20:02:52") == datetime(2025, 12, 3, 20, 2, 52)
    assert parse_timestamp("03/12/2025 20:02") is None
    assert parse_month("2026-05") == date(2026, 5, 1)
    assert parse_month("2026-5") is None
    assert parse_month("2026-13") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Ksh 50,500", (Decimal("50500"), "KES")),
        ("KSh. 1,200", (Decimal("1200"), "KES")),
        ("Kshs. 1,200", (Decimal("1200"), "KES")),
        ("KES 12,000", (Decimal("12000"), "KES")),
        ("$450", (Decimal("450"), "USD")),
        ("USD 450.50", (Decimal("450.50"), "USD")),
        ("40000", (Decimal("40000"), None)),
        ("12,00", None),  # badly placed thousands separator
        ("Ksh", None),
        ("", None),
    ],
)
def test_parse_money_text(raw, expected):
    assert parse_money_text(raw) == expected


def test_parse_amount_keeps_exact_decimals():
    assert parse_amount("387.60") == Decimal("387.60")
    assert parse_amount("-210000") == Decimal("-210000")
    assert parse_amount("1,000") is None
    assert parse_amount("") is None


def test_small_helpers():
    assert clean_text("  Data   Science ") == "Data Science"
    assert clean_text("   ") is None
    assert normalise_currency(" kes ") == "KES"
    assert normalise_currency("") is None
    assert slug("UI/UX Design") == "ui-ux-design"
    assert slug("Google Ads") == "google-ads"
