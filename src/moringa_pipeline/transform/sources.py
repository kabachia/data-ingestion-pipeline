"""Cleaning rules for each source: raw DataFrame in, (clean rows, rejected rows) out.

Every input row ends up in exactly one of the two outputs. A rejected row gets the reason
code of the first rule it breaks, in the order the rules are listed in each function. The
rules are documented in the README under "Data cleaning rules".

The functions do no I/O, so they are unit-tested directly with small DataFrames.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd

from moringa_pipeline.transform.fx import FxRates
from moringa_pipeline.transform.mappings import Mappings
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
)

APPLICATION_STATUSES = {"applied", "admitted", "enrolled", "rejected", "withdrawn"}
PAYMENT_TYPES = {"payment", "refund"}

# Staging columns for each source, in table order (excluding the _ lineage columns).
STAGING_COLUMNS: dict[str, list[str]] = {
    "program_fees": ["program_lineage", "program_name", "effective_from", "fee_kes"],
    "intakes": ["intake_code", "start_date"],
    "leads": [
        "lead_id", "identity_key", "email_normalised", "phone_e164", "full_name",
        "program_lineage", "lead_source", "campaign_code", "campaign_name", "channel",
        "campaign_unmatched", "created_date", "updated_at",
    ],
    "applications": [
        "application_id", "lead_id", "identity_key", "email_normalised", "program_lineage",
        "intake_code", "status", "applied_date", "decision_date",
    ],
    "payments": [
        "transaction_id", "identity_key", "email_normalised", "application_id", "payment_type",
        "amount_original", "currency_original", "fx_rate_to_kes", "amount_kes", "payment_date",
    ],
    "campaigns": [
        "campaign_code", "campaign_name", "channel", "month_start", "spend_original",
        "currency_original", "fx_rate_to_kes", "spend_kes",
    ],
}  # fmt: skip


@dataclass(frozen=True)
class TransformContext:
    as_of_date: date
    mappings: Mappings
    fx: FxRates
    intake_codes: frozenset[str]


@dataclass
class SourceResult:
    clean: pd.DataFrame  # STAGING_COLUMNS[source] + _source_row_number
    rejects: pd.DataFrame  # _source_row_number, reason_code, reason_detail


class Rejector:
    """Tracks the first failed rule for each row."""

    def __init__(self, index: pd.Index):
        self.reason = pd.Series(None, index=index, dtype=object)
        self.detail = pd.Series(None, index=index, dtype=object)

    @property
    def ok(self) -> pd.Series:
        return self.reason.isna()

    def reject(self, bad: pd.Series, code: str, detail: pd.Series | str) -> None:
        new = bad.fillna(False).astype(bool) & self.ok
        self.reason[new] = code
        self.detail[new] = detail if isinstance(detail, str) else detail[new]

    def result(self, df: pd.DataFrame, columns: list[str]) -> SourceResult:
        ok = self.ok
        clean = df.loc[ok, [*columns, "_source_row_number"]].reset_index(drop=True)
        rejects = pd.DataFrame(
            {
                "_source_row_number": df.loc[~ok, "_source_row_number"],
                "reason_code": self.reason[~ok],
                "reason_detail": self.detail[~ok],
            }
        ).reset_index(drop=True)
        return SourceResult(clean, rejects)


# --- helpers -----------------------------------------------------------------------------


def _blank(series: pd.Series) -> pd.Series:
    return series.fillna("").str.strip().eq("")


def _missing(series: pd.Series) -> pd.Series:
    return series.isna()


def _describe(name: str, raw: pd.Series) -> pd.Series:
    return name + " = " + raw.fillna("").map(repr)


def _gt(series: pd.Series, limit: Any) -> pd.Series:
    return series.map(lambda v: v is not None and not pd.isna(v) and v > limit)


def _map(series: pd.Series, fn: Callable[[Any], Any]) -> pd.Series:
    """Apply ``fn`` to each value. Unlike ``Series.map``, a None result stays None
    instead of becoming NaN (which is truthy and would pass for a value)."""
    return _apply(fn, series)


def _apply(fn: Callable[..., Any], *columns: pd.Series) -> pd.Series:
    """Row-wise call over aligned columns, keeping Python objects (dates, Decimals).

    A column of only True/False becomes a real bool column, so ``~`` negates it. On an
    object column ``~True`` is -2, which is truthy.
    """
    values = [fn(*row) for row in zip(*columns, strict=True)]
    is_flag = bool(values) and all(isinstance(v, bool) for v in values)
    return pd.Series(values, index=columns[0].index, dtype=bool if is_flag else object)


def _identity(email: pd.Series, phone: pd.Series | None = None) -> pd.Series:
    """'email:<email>' when there is an email, else 'phone:<E.164>' (if phones are given)."""
    phone = phone if phone is not None else pd.Series(None, index=email.index, dtype=object)
    return _apply(lambda e, p: f"email:{e}" if e else (f"phone:{p}" if p else None), email, phone)


def _reject_duplicate_keys(rej: Rejector, df: pd.DataFrame, key: list[str]) -> None:
    """Among rows still valid, a repeat of an earlier row's key is a duplicate."""
    dup = df[key].where(rej.ok).duplicated(keep="first") & rej.ok
    rej.reject(dup, "DUPLICATE_KEY", "repeats an earlier row's " + "/".join(key))


def _convert(ctx: TransformContext, amount: pd.Series, currency: pd.Series, on: pd.Series):
    rate = _apply(lambda c, d: ctx.fx.rate(c, d) if c and d else None, currency, on)
    kes = _apply(lambda a, r: FxRates.to_kes(a, r) if a is not None and r else None, amount, rate)
    return rate, kes


# --- reference tables --------------------------------------------------------------------


def program_fees(raw: pd.DataFrame, ctx: TransformContext) -> SourceResult:
    df = pd.DataFrame({"_source_row_number": raw["_source_row_number"]})
    df["program_name"] = _map(raw["program"], clean_text)
    df["program_lineage"] = _map(raw["program"], ctx.mappings.program_lineage)
    df["effective_from"] = _map(raw["effective_from"], parse_date)
    df["fee_kes"] = _map(raw["fee_kes"], parse_amount)

    rej = Rejector(df.index)
    rej.reject(
        _missing(df["program_lineage"]), "UNKNOWN_PROGRAM", _describe("program", raw["program"])
    )
    rej.reject(
        _missing(df["effective_from"]),
        "INVALID_DATE",
        _describe("effective_from", raw["effective_from"]),
    )
    rej.reject(
        _missing(df["fee_kes"]) | _map(df["fee_kes"], lambda v: v is not None and v < 0),
        "INVALID_AMOUNT",
        _describe("fee_kes", raw["fee_kes"]),
    )
    _reject_duplicate_keys(rej, df, ["program_lineage", "effective_from"])
    return rej.result(df, STAGING_COLUMNS["program_fees"])


def intakes(raw: pd.DataFrame, ctx: TransformContext) -> SourceResult:
    df = pd.DataFrame({"_source_row_number": raw["_source_row_number"]})
    df["intake_code"] = _map(raw["intake"], clean_text)
    df["start_date"] = _map(raw["start_date"], parse_date)

    rej = Rejector(df.index)
    rej.reject(
        ~df["intake_code"].fillna("").str.fullmatch(r"\d{4}-(0[1-9]|1[0-2])"),
        "INVALID_INTAKE",
        _describe("intake", raw["intake"]),
    )
    rej.reject(
        _missing(df["start_date"]), "INVALID_DATE", _describe("start_date", raw["start_date"])
    )
    _reject_duplicate_keys(rej, df, ["intake_code"])
    return rej.result(df, STAGING_COLUMNS["intakes"])


# --- source extracts ---------------------------------------------------------------------


def leads(raw: pd.DataFrame, ctx: TransformContext) -> SourceResult:
    m = ctx.mappings
    df = pd.DataFrame({"_source_row_number": raw["_source_row_number"]})
    df["lead_id"] = _map(raw["lead_id"], clean_text)
    df["email_normalised"] = _map(raw["email"], normalise_email)
    df["phone_e164"] = _map(raw["phone"], normalise_phone)
    df["identity_key"] = _identity(df["email_normalised"], df["phone_e164"])
    df["full_name"] = _map(raw["full_name"], clean_text)
    df["program_lineage"] = _map(raw["program_interest"], m.program_lineage)
    df["lead_source"] = _map(raw["source"], m.channel)

    no_campaign = _map(raw["campaign"], m.is_no_campaign)
    campaign = _map(raw["campaign"], lambda v: None if m.is_no_campaign(v) else m.lead_campaign(v))
    df["campaign_code"] = _map(campaign, lambda c: c.code if c else None)
    df["campaign_name"] = _map(campaign, lambda c: c.name if c else None)
    # A recognised campaign decides the channel; otherwise the lead's source does.
    df["channel"] = _apply(lambda c, s: c.channel if c else s, campaign, df["lead_source"])
    # Unrecognised campaign text is kept (channel from source) and flagged, not rejected.
    df["campaign_unmatched"] = ~no_campaign & campaign.isna()
    df["created_date"] = _map(raw["created_date"], parse_date)
    df["updated_at"] = _map(raw["updated_at"], parse_timestamp)

    rej = Rejector(df.index)
    rej.reject(_missing(df["lead_id"]), "MISSING_KEY", "lead_id is blank")
    rej.reject(
        ~_blank(raw["email"]) & _missing(df["email_normalised"]),
        "INVALID_EMAIL",
        _describe("email", raw["email"]),
    )
    rej.reject(_missing(df["identity_key"]), "NO_IDENTITY", "no usable email or phone")
    rej.reject(
        ~_blank(raw["program_interest"]) & _missing(df["program_lineage"]),
        "UNKNOWN_PROGRAM",
        _describe("program_interest", raw["program_interest"]),
    )
    rej.reject(_missing(df["lead_source"]), "UNKNOWN_SOURCE", _describe("source", raw["source"]))
    rej.reject(
        _missing(df["created_date"]), "INVALID_DATE", _describe("created_date", raw["created_date"])
    )
    rej.reject(
        _gt(df["created_date"], ctx.as_of_date),
        "FUTURE_DATE",
        _describe("created_date", raw["created_date"]),
    )
    rej.reject(
        _missing(df["updated_at"]), "INVALID_TIMESTAMP", _describe("updated_at", raw["updated_at"])
    )
    _reject_duplicate_keys(rej, df, ["lead_id"])
    return rej.result(df, STAGING_COLUMNS["leads"])


def applications(raw: pd.DataFrame, ctx: TransformContext) -> SourceResult:
    df = pd.DataFrame({"_source_row_number": raw["_source_row_number"]})
    df["application_id"] = _map(raw["application_id"], clean_text)
    df["lead_id"] = _map(raw["lead_id"], clean_text)
    df["email_normalised"] = _map(raw["email"], normalise_email)
    df["identity_key"] = _identity(df["email_normalised"])
    df["program_lineage"] = _map(raw["program"], ctx.mappings.program_lineage)
    df["intake_code"] = _map(raw["intake"], clean_text)
    df["status"] = _map(raw["status"], lambda v: (clean_text(v) or "").lower() or None)
    df["applied_date"] = _map(raw["applied_date"], parse_date)
    df["decision_date"] = _map(raw["decision_date"], parse_date)

    rej = Rejector(df.index)
    rej.reject(_missing(df["application_id"]), "MISSING_KEY", "application_id is blank")
    rej.reject(_missing(df["identity_key"]), "NO_IDENTITY", _describe("email", raw["email"]))
    rej.reject(
        _missing(df["program_lineage"]), "UNKNOWN_PROGRAM", _describe("program", raw["program"])
    )
    rej.reject(
        ~df["intake_code"].isin(ctx.intake_codes),
        "UNKNOWN_INTAKE",
        _describe("intake", raw["intake"]),
    )
    rej.reject(
        ~df["status"].isin(APPLICATION_STATUSES),
        "INVALID_STATUS",
        _describe("status", raw["status"]),
    )
    rej.reject(
        _missing(df["applied_date"]), "INVALID_DATE", _describe("applied_date", raw["applied_date"])
    )
    rej.reject(
        ~_blank(raw["decision_date"]) & _missing(df["decision_date"]),
        "INVALID_DATE",
        _describe("decision_date", raw["decision_date"]),
    )
    future = _gt(df["applied_date"], ctx.as_of_date) | _gt(df["decision_date"], ctx.as_of_date)
    rej.reject(
        future,
        "FUTURE_DATE",
        "applied_date = "
        + _map(raw["applied_date"], repr)
        + ", decision_date = "
        + _map(raw["decision_date"], repr),
    )
    before = _apply(lambda a, d: bool(a and d and d < a), df["applied_date"], df["decision_date"])
    rej.reject(
        before,
        "DECISION_BEFORE_APPLICATION",
        "applied_date = "
        + _map(raw["applied_date"], repr)
        + ", decision_date = "
        + _map(raw["decision_date"], repr),
    )
    _reject_duplicate_keys(rej, df, ["application_id"])
    return rej.result(df, STAGING_COLUMNS["applications"])


def payments(raw: pd.DataFrame, ctx: TransformContext) -> SourceResult:
    df = pd.DataFrame({"_source_row_number": raw["_source_row_number"]})
    df["transaction_id"] = _map(raw["transaction_id"], clean_text)
    df["email_normalised"] = _map(raw["student_email"], normalise_email)
    df["identity_key"] = _identity(df["email_normalised"])
    df["application_id"] = _map(raw["application_id"], clean_text)
    df["payment_type"] = _map(raw["type"], lambda v: (clean_text(v) or "").lower() or None)
    df["amount_original"] = _map(raw["amount"], parse_amount)
    df["currency_original"] = _map(raw["currency"], normalise_currency)
    df["payment_date"] = _map(raw["payment_date"], parse_date)
    df["fx_rate_to_kes"], df["amount_kes"] = _convert(
        ctx, df["amount_original"], df["currency_original"], df["payment_date"]
    )

    rej = Rejector(df.index)
    rej.reject(_missing(df["transaction_id"]), "MISSING_KEY", "transaction_id is blank")
    rej.reject(
        _missing(df["identity_key"]),
        "NO_IDENTITY",
        _describe("student_email", raw["student_email"]),
    )
    rej.reject(
        _missing(df["amount_original"]) | _map(df["amount_original"], lambda v: v == 0),
        "INVALID_AMOUNT",
        _describe("amount", raw["amount"]),
    )
    rej.reject(
        ~df["currency_original"].isin(ctx.fx.currencies),
        "UNKNOWN_CURRENCY",
        _describe("currency", raw["currency"]),
    )
    rej.reject(
        ~df["payment_type"].isin(PAYMENT_TYPES),
        "INVALID_PAYMENT_TYPE",
        _describe("type", raw["type"]),
    )
    # A payment is positive and a refund negative.
    wrong_sign = _apply(
        lambda t, a: a is not None and ((t == "payment") != (a > 0)),
        df["payment_type"],
        df["amount_original"],
    )
    rej.reject(
        wrong_sign,
        "AMOUNT_SIGN_MISMATCH",
        "type = " + _map(raw["type"], repr) + ", amount = " + _map(raw["amount"], repr),
    )
    rej.reject(
        _missing(df["payment_date"]), "INVALID_DATE", _describe("payment_date", raw["payment_date"])
    )
    rej.reject(
        _gt(df["payment_date"], ctx.as_of_date),
        "FUTURE_DATE",
        _describe("payment_date", raw["payment_date"]),
    )
    rej.reject(_missing(df["fx_rate_to_kes"]), "NO_FX_RATE", "no rate for currency on payment_date")
    _reject_duplicate_transactions(rej, df)
    return rej.result(df, STAGING_COLUMNS["payments"])


def _reject_duplicate_transactions(rej: Rejector, df: pd.DataFrame) -> None:
    """A transaction ID seen more than once in a file.

    If every copy is identical after normalisation, the first is kept and the others are
    rejected as DUPLICATE_TRANSACTION. If the copies disagree (amount, date, payer, ...),
    the right one is unknown, so all of them go to rejects as CONFLICTING_TRANSACTION for
    Finance to resolve.
    """
    compare = ["identity_key", "application_id", "payment_type", "amount_original",
               "currency_original", "payment_date"]  # fmt: skip
    valid = df[rej.ok]
    ids = valid["transaction_id"]
    # One hash per row of the compared values; copies that agree share a hash.
    signature = pd.util.hash_pandas_object(valid[compare].astype(str), index=False)
    copies = ids.map(ids.value_counts())
    variants = signature.groupby(ids).transform("nunique")
    conflicting = valid.index[(copies > 1) & (variants > 1)]
    repeated = valid.index[valid.duplicated(subset=["transaction_id"], keep="first")]

    rej.reject(
        pd.Series(df.index.isin(conflicting), index=df.index),
        "CONFLICTING_TRANSACTION",
        "copies of this transaction_id differ",
    )
    rej.reject(
        pd.Series(df.index.isin(repeated), index=df.index),
        "DUPLICATE_TRANSACTION",
        "identical copy of an earlier row",
    )


def campaigns(raw: pd.DataFrame, ctx: TransformContext) -> SourceResult:
    df = pd.DataFrame({"_source_row_number": raw["_source_row_number"]})
    campaign = _apply(ctx.mappings.spend_campaign, raw["campaign"], raw["channel"])
    df["campaign_code"] = _map(campaign, lambda c: c.code if c else None)
    df["campaign_name"] = _map(campaign, lambda c: c.name if c else None)
    df["channel"] = _map(campaign, lambda c: c.channel if c else None)
    df["month_start"] = _map(raw["month"], parse_month)
    money = _map(raw["spend"], parse_money_text)
    df["spend_original"] = _map(money, lambda m: m[0] if m else None)
    marker = _map(money, lambda m: m[1] if m else None)
    column = _map(raw["currency"], normalise_currency)
    # The currency column wins; a blank one falls back to the symbol in the spend text.
    df["currency_original"] = _apply(lambda col, mark: col or mark, column, marker)
    df["fx_rate_to_kes"], df["spend_kes"] = _convert(
        ctx, df["spend_original"], df["currency_original"], df["month_start"]
    )

    rej = Rejector(df.index)
    rej.reject(
        _missing(df["campaign_code"]),
        "UNKNOWN_CAMPAIGN",
        "campaign = " + _map(raw["campaign"], repr) + ", channel = " + _map(raw["channel"], repr),
    )
    rej.reject(_missing(df["month_start"]), "INVALID_MONTH", _describe("month", raw["month"]))
    rej.reject(_missing(df["spend_original"]), "INVALID_AMOUNT", _describe("spend", raw["spend"]))
    rej.reject(
        _apply(lambda col, mark: bool(col and mark and col != mark), column, marker),
        "CURRENCY_CONFLICT",
        "spend = " + _map(raw["spend"], repr) + ", currency = " + _map(raw["currency"], repr),
    )
    rej.reject(
        ~df["currency_original"].isin(ctx.fx.currencies),
        "UNKNOWN_CURRENCY",
        "spend = " + _map(raw["spend"], repr) + ", currency = " + _map(raw["currency"], repr),
    )
    rej.reject(_missing(df["fx_rate_to_kes"]), "NO_FX_RATE", "no rate for currency in that month")
    _reject_duplicate_keys(rej, df, ["campaign_code", "month_start"])
    return rej.result(df, STAGING_COLUMNS["campaigns"])


CLEANERS: dict[str, Callable[[pd.DataFrame, TransformContext], SourceResult]] = {
    "program_fees": program_fees,
    "intakes": intakes,
    "leads": leads,
    "applications": applications,
    "payments": payments,
    "campaigns": campaigns,
}
