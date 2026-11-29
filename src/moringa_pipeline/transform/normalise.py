"""Normalise single values. Each function returns ``None`` when the value is missing or
cannot be read, and the caller decides whether that is a reject or an allowed blank.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# --- text --------------------------------------------------------------------------------


def clean_text(value: str | None) -> str | None:
    """Trim and collapse inner whitespace. Blank becomes None."""
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def alias_key(value: str) -> str:
    """Key for matching names regardless of case, spaces and punctuation."""
    return re.sub(r"[^a-z0-9]", "", value.lower())


def slug(value: str) -> str:
    """URL-style code: 'UI/UX Design' -> 'ui-ux-design', 'Google Ads' -> 'google-ads'."""
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


# --- email -------------------------------------------------------------------------------

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalise_email(value: str | None) -> str | None:
    """Lower-case, trim, and drop a '+tag' from the local part.

    'Rose.Omondi+promo@Mailbox.example ' -> 'rose.omondi@mailbox.example'. Sub-addresses
    reach the same mailbox, and in this data they are the only reason a payment's email
    differs from its application's email. Returns None for blank or malformed emails.
    """
    if value is None:
        return None
    email = value.strip().lower()
    if not email or not _EMAIL.match(email):
        return None
    local, domain = email.split("@")
    local = local.split("+", 1)[0]
    if not local:
        return None
    return f"{local}@{domain}"


# --- phone -------------------------------------------------------------------------------


def normalise_phone(value: str | None) -> str | None:
    """Kenyan number in E.164 form, '+254' followed by 9 digits.

    Accepts any spacing or punctuation around: 0712345678, 712345678, 254712345678,
    +254 712 345678, 0712-345-678. Mobile (7xx) and newer (1xx) prefixes are both valid.
    Anything else returns None.
    """
    if value is None:
        return None
    digits = re.sub(r"\D", "", value)
    if len(digits) == 12 and digits.startswith("254"):
        national = digits[3:]
    elif len(digits) == 10 and digits.startswith("0"):
        national = digits[1:]
    elif len(digits) == 9:
        national = digits
    else:
        return None
    if national[0] not in "17":
        return None
    return "+254" + national


# --- dates -------------------------------------------------------------------------------

_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_NUMERIC_DATE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$")
_TEXT_DATE = re.compile(r"^(\d{1,2}) ([A-Za-z]+) (\d{4})$")
_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}


# Every month name or abbreviation, longest first, for use inside a regular expression.
MONTH_PATTERN = "|".join(sorted(_MONTHS, key=len, reverse=True))


def month_number(name: str) -> int | None:
    """'Mar', 'march', 'MARCH' -> 3."""
    return _MONTHS.get(name.strip().lower())


def parse_date(value: str | None) -> date | None:
    """Read the date formats found in the sources.

    * ISO ``2026-03-07``.
    * Numeric ``07/03/2026`` or ``07-03-2026``: day first (README_data.md), unless the
      second number is above 12 and the first is not, which can only be month first
      (``12-21-2025`` is 21 December 2025).
    * Text ``7 Mar 2026`` or ``7 March 2026``.

    Impossible dates (31 February) return None.
    """
    if value is None:
        return None
    text = value.strip()
    try:
        if m := _ISO_DATE.match(text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _NUMERIC_DATE.match(text):
            first, second, year = int(m[1]), int(m[2]), int(m[3])
            if second > 12 and first <= 12:
                return date(year, first, second)
            return date(year, second, first)
        if m := _TEXT_DATE.match(text):
            month = month_number(m[2])
            return date(int(m[3]), month, int(m[1])) if month else None
    except ValueError:
        return None
    return None


def parse_timestamp(value: str | None) -> datetime | None:
    """'2025-12-03 20:02:52' -> datetime (no time zone; the source has none)."""
    if value is None:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def parse_month(value: str | None) -> date | None:
    """'2026-05' -> 2026-05-01."""
    if value is None or not re.fullmatch(r"\d{4}-\d{2}", value.strip()):
        return None
    year, month = value.strip().split("-")
    try:
        return date(int(year), int(month), 1)
    except ValueError:
        return None


# --- money -------------------------------------------------------------------------------

_AMOUNT = re.compile(r"^-?\d+(\.\d+)?$")
_MONEY_TEXT = re.compile(
    r"^(?P<marker>kshs?\.?|kes|usd|us\$|\$)?\s*(?P<number>\d{1,3}(,\d{3})+|\d+)(?P<cents>\.\d+)?$",
    re.IGNORECASE,
)
_MARKER_CURRENCY = {
    "ksh": "KES",
    "kshs": "KES",
    "kes": "KES",
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
}


def parse_amount(value: str | None) -> Decimal | None:
    """Plain decimal number, optionally negative: '-387.60' -> Decimal('-387.60')."""
    if value is None or not _AMOUNT.match(value.strip()):
        return None
    try:
        return Decimal(value.strip())
    except InvalidOperation:
        return None


def parse_money_text(value: str | None) -> tuple[Decimal, str | None] | None:
    """Spend typed into a spreadsheet: 'Ksh 50,500', 'KSh. 1,200', '$450', '40000'.

    Returns (amount, currency implied by the marker, or None if there is no marker).
    Thousands separators must be well placed ('1,200', not '12,00').
    """
    if value is None:
        return None
    m = _MONEY_TEXT.match(value.strip())
    if not m:
        return None
    amount = Decimal(m["number"].replace(",", "") + (m["cents"] or ""))
    marker = (m["marker"] or "").lower().rstrip(".")
    return amount, _MARKER_CURRENCY.get(marker) if marker else None


def normalise_currency(value: str | None) -> str | None:
    """'kes ' -> 'KES'. Blank becomes None."""
    cleaned = clean_text(value)
    return cleaned.upper() if cleaned else None
