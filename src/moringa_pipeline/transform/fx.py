"""Exchange rates to KES from conf/fx_rates.csv.

The approach is a static rate table kept in the repo. A rate applies from its
``valid_from`` date until the next row for the same currency, so dated rates can be added
later without code changes. The amount in KES is ``amount x rate``, rounded half-up to
cents.
"""

from __future__ import annotations

import csv
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

CENTS = Decimal("0.01")


@dataclass(frozen=True)
class FxRate:
    currency: str
    valid_from: date
    rate_to_kes: Decimal
    rate_source: str


class FxRates:
    def __init__(self, rates: list[FxRate]):
        self.rates = sorted(rates, key=lambda r: (r.currency, r.valid_from))
        self._by_currency: dict[str, list[FxRate]] = {}
        for rate in self.rates:
            if rate.rate_to_kes <= 0:
                raise ValueError(f"rate for {rate.currency} on {rate.valid_from} must be positive")
            self._by_currency.setdefault(rate.currency, []).append(rate)
        if "KES" not in self._by_currency:
            raise ValueError("fx rates must include KES")

    @property
    def currencies(self) -> set[str]:
        return set(self._by_currency)

    def rate(self, currency: str, on: date) -> Decimal | None:
        """Rate valid on a date, or None if the currency is unknown or the date too early."""
        rates = self._by_currency.get(currency)
        if not rates:
            return None
        i = bisect_right([r.valid_from for r in rates], on)
        return rates[i - 1].rate_to_kes if i else None

    @staticmethod
    def to_kes(amount: Decimal, rate: Decimal) -> Decimal:
        return (amount * rate).quantize(CENTS, rounding=ROUND_HALF_UP)


def load_fx_rates(path: Path) -> FxRates:
    with open(path, newline="", encoding="utf-8") as fh:
        return FxRates(
            [
                FxRate(
                    row["currency"].strip().upper(),
                    date.fromisoformat(row["valid_from"].strip()),
                    Decimal(row["rate_to_kes"].strip()),
                    row["rate_source"].strip(),
                )
                for row in csv.DictReader(fh)
            ]
        )
