"""Make a larger copy of the source extracts for performance testing.

Each source file is written ``factor`` times. Copy 0 is the original data; every other copy
gets new keys and new people, so the copies are distinct records rather than duplicates:

* IDs (lead, application, transaction) get a suffix: ``L-00001`` -> ``L-00001-S007``.
  A blank or unknown ID stays blank or unknown, so orphans stay orphans.
* Emails get a suffix in the local part, keeping their case and ``+tags``:
  ``Rose+promo@X.example`` -> ``Rose.s7+promo@X.example``.
* Phones get three digits replaced, keeping their format: ``0712 345 678`` -> ``0712 007 678``.

Everything else is copied as it is, including the dirty values, so the whole pipeline is
exercised at scale with the same mix of problems. Dates are unchanged. Campaign spend and the
reference tables are copied once: spend per lead in a scaled warehouse is not meaningful.
"""

from __future__ import annotations

import csv
import re
import shutil
from pathlib import Path

SCALED = {"leads", "applications", "payments"}


def _suffix_id(value: str, copy: int) -> str:
    return f"{value}-S{copy:03d}" if value.strip() and copy else value


def _suffix_email(value: str, copy: int) -> str:
    if not copy or "@" not in value:
        return value
    local, domain = value.split("@", 1)
    base, plus, tag = local.partition("+")
    return f"{base}.s{copy}{plus}{tag}@{domain}"


def _vary_phone(value: str, copy: int) -> str:
    """Replace the 4th- to 6th-last digits with the copy number, keeping punctuation."""
    positions = [i for i, ch in enumerate(value) if ch.isdigit()]
    if not copy or len(positions) < 9:
        return value
    chars = list(value)
    for position, digit in zip(positions[-6:-3], f"{copy:03d}", strict=True):
        chars[position] = digit
    return "".join(chars)


def _copy_row(source: str, row: dict[str, str], copy: int) -> dict[str, str]:
    row = dict(row)
    if source == "leads":
        row["lead_id"] = _suffix_id(row["lead_id"], copy)
        row["email"] = _suffix_email(row["email"], copy)
        row["phone"] = _vary_phone(row["phone"], copy)
    elif source == "applications":
        row["application_id"] = _suffix_id(row["application_id"], copy)
        row["lead_id"] = _suffix_id(row["lead_id"], copy)
        row["email"] = _suffix_email(row["email"], copy)
    elif source == "payments":
        row["transaction_id"] = _suffix_id(row["transaction_id"], copy)
        row["application_id"] = _suffix_id(row["application_id"], copy)
        row["student_email"] = _suffix_email(row["student_email"], copy)
    return row


def scale_extracts(source_dir: Path, out_dir: Path, factor: int) -> dict[str, int]:
    """Write ``factor`` copies of leads, applications and payments to out_dir.

    Returns rows written per file. Other CSVs are copied unchanged.
    """
    if factor < 1:
        raise ValueError("factor must be at least 1")
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, int] = {}
    for path in sorted(source_dir.glob("*.csv")):
        source = re.sub(r"\.csv$", "", path.name)
        if source not in SCALED:
            shutil.copy(path, out_dir / path.name)
            with open(path, encoding="utf-8") as fh:
                written[source] = sum(1 for _ in fh) - 1
            continue
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header, rows = reader.fieldnames or [], list(reader)
        with open(out_dir / path.name, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=header)
            writer.writeheader()
            for copy in range(factor):
                writer.writerows(_copy_row(source, row, copy) for row in rows)
        written[source] = len(rows) * factor
    return written
