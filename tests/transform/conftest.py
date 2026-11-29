from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from moringa_pipeline.transform.fx import load_fx_rates
from moringa_pipeline.transform.mappings import load_mappings
from moringa_pipeline.transform.sources import TransformContext

CONF = Path(__file__).resolve().parents[2] / "conf"


@pytest.fixture(scope="session")
def mappings():
    return load_mappings(CONF / "mappings.yaml")


@pytest.fixture(scope="session")
def ctx(mappings):
    return TransformContext(
        as_of_date=date(2026, 11, 20),
        mappings=mappings,
        fx=load_fx_rates(CONF / "fx_rates.csv"),
        intake_codes=frozenset({"2026-01", "2026-03", "2026-05"}),
    )


def make_raw(rows: list[dict]) -> pd.DataFrame:
    """Raw rows as the transform receives them: all text, record numbers from 2."""
    df = pd.DataFrame(rows, dtype=object).fillna("")
    df["_source_row_number"] = range(2, len(df) + 2)
    return df


def reasons(result) -> dict[int, str]:
    return dict(
        zip(result.rejects["_source_row_number"], result.rejects["reason_code"], strict=True)
    )
