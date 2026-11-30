"""The analytical queries in sql/queries, by name (q1_funnel, q2_marketing_cost, ...)."""

from __future__ import annotations

from importlib import resources

import pandas as pd
from sqlalchemy import Engine


def available() -> dict[str, str]:
    """Query name -> SQL text, in name order."""
    folder = resources.files("moringa_pipeline") / "sql" / "queries"
    files = sorted(f for f in folder.iterdir() if f.name.endswith(".sql"))
    return {f.name.removesuffix(".sql"): f.read_text(encoding="utf-8") for f in files}


def resolve(name: str) -> str:
    """Accept the full name or its short form: 'q1' -> 'q1_funnel'."""
    queries = available()
    if name in queries:
        return name
    matches = [q for q in queries if q.split("_", 1)[0] == name]
    if len(matches) != 1:
        raise KeyError(f"unknown query {name!r}; choose from {', '.join(queries)}")
    return matches[0]


def run_query(engine: Engine, name: str) -> pd.DataFrame:
    sql = available()[resolve(name)]
    with engine.connect() as conn:
        cursor = conn.connection.driver_connection.cursor()
        cursor.execute(sql)
        columns = [c.name for c in cursor.description]
        # dtype=object keeps the database's values as they are: Decimal stays exact and a
        # null stays None, instead of pandas turning an integer column with a gap into floats.
        return pd.DataFrame(cursor.fetchall(), columns=columns, dtype=object)
