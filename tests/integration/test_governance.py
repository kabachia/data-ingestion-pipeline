"""Pseudonymised analyst access, logged re-identification, and the database roles that keep
personal and finance data from people who do not need them (docs/governance.md)."""

import hashlib
import re
import shutil
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from tests.integration.test_pipeline import FIXTURE, rows, run_pipeline

pytestmark = pytest.mark.integration

ROLES_SQL = Path(__file__).resolve().parents[2] / "sql" / "admin" / "roles.sql"


@pytest.fixture(scope="module")
def engine(test_engine, tmp_path_factory):
    from tests.conftest import reset_data

    reset_data(test_engine)
    data_dir = tmp_path_factory.mktemp("fixture")
    for csv in FIXTURE.glob("*.csv"):
        shutil.copy(csv, data_dir)
    run_pipeline(test_engine, data_dir)
    yield test_engine
    reset_data(test_engine)


def test_analyst_view_has_tokens_not_personal_data(engine):
    people = rows(engine, "select * from analytics.person")
    columns = rows(
        engine,
        "select column_name from information_schema.columns "
        "where table_schema = 'analytics' and table_name = 'person'",
    )

    assert people
    assert {c for (c,) in columns}.isdisjoint({"email_normalised", "phone_e164", "full_name"})
    for row in people:
        for value in row:
            assert "@" not in str(value) and "+254" not in str(value)
    tokens = [r[1] for r in people]
    assert all(re.fullmatch(r"[0-9a-f]{64}", t) for t in tokens)
    assert len(set(tokens)) == len(tokens)


def test_tokens_are_stable_but_not_a_plain_hash(engine):
    email, token = rows(
        engine,
        "select p.email_normalised, a.email_token from dw.dim_person p "
        "join analytics.person a using (person_key) where p.email_normalised is not null "
        "order by person_key limit 1",
    )[0]

    # Deterministic, so analysts can still count and de-duplicate people...
    assert rows(
        engine, "select email_token from analytics.person where email_token = :t", t=token
    ) == [(token,)]
    # ...but hashing a guessed email does not find it: the key is needed.
    assert hashlib.sha256(email.encode()).hexdigest() != token
    guessed = rows(
        engine,
        "select encode(hmac(convert_to(:e, 'UTF8'), 'a guessed key', 'sha256'), 'hex')",
        e=email,
    )[0][0]
    assert guessed != token


def test_reidentification_needs_a_reason_and_is_logged(engine):
    token, email = rows(
        engine,
        "select a.person_token, p.email_normalised from analytics.person a "
        "join dw.dim_person p using (person_key) order by person_key limit 1",
    )[0]

    with pytest.raises(DBAPIError, match="state the reason"), engine.begin() as conn:
        conn.execute(text("select * from private.reidentify(:t, 'why')"), {"t": token})

    reason = "Erasure request ER-0001: locate records"
    with engine.begin() as conn:  # committed: a rolled-back call leaves no row (see roles.sql)
        found = conn.execute(
            text("select email from private.reidentify(:t, :r)"), {"t": token, "r": reason}
        ).fetchall()
        missing = conn.execute(
            text("select email from private.reidentify('nope', :r)"), {"r": reason}
        ).fetchall()

    assert [tuple(r) for r in found] == [(email,)]
    assert missing == []
    log = rows(
        engine,
        "select person_token, reason, found, requested_by = session_user "
        "from ops.reidentification_log order by log_id desc limit 2",
    )
    assert log == [("nope", reason, False, True), (token, reason, True, True)]


def _can_create_roles(engine) -> bool:
    return rows(
        engine, "select rolsuper or rolcreaterole from pg_roles where rolname = current_user"
    )[0][0]


def _as_role(engine, role: str, sql: str):
    with engine.begin() as conn:
        conn.execute(text(f"set local role {role}"))
        return conn.execute(text(sql)).fetchall()


def test_database_roles_keep_finance_and_personal_data_apart(engine):
    if not _can_create_roles(engine):
        pytest.skip("needs a database user with CREATEROLE (CI has one)")
    with engine.begin() as conn:
        conn.connection.driver_connection.execute(ROLES_SQL.read_text())
    denied = (ProgrammingError, DBAPIError)

    # Admissions: the funnel, pseudonymised people, whether someone paid; no amounts.
    assert _as_role(engine, "bi_admissions", "select count(*) from mart.funnel")[0][0] > 0
    assert _as_role(engine, "bi_admissions", "select count(*) from analytics.person")[0][0] > 0
    assert _as_role(engine, "bi_admissions", "select count(payment_date) from dw.fct_payment")
    for sql in [
        "select * from mart.revenue",
        "select sum(amount_kes) from dw.fct_payment",
        "select email_normalised from dw.dim_person",
        "select * from raw.leads",
        "select * from ops.rejects",
        "select * from private.pseudonym_key",
        "select * from private.reidentify('x', 'a long enough reason')",
    ]:
        with pytest.raises(denied, match="permission denied"):
            _as_role(engine, "bi_admissions", sql)

    # Finance: revenue and amounts too, but still no personal data.
    assert _as_role(engine, "bi_finance", "select count(*) from mart.revenue")[0][0] > 0
    assert _as_role(engine, "bi_finance", "select sum(amount_kes) from dw.fct_payment")
    with pytest.raises(denied, match="permission denied"):
        _as_role(engine, "bi_finance", "select full_name from dw.dim_person")

    # The steward re-identifies through the logged function, never by reading the key.
    token = rows(engine, "select person_token from analytics.person limit 1")[0][0]
    found = _as_role(
        engine, "pii_steward", f"select email from private.reidentify('{token}', 'erasure test')"
    )
    assert len(found) == 1
    with pytest.raises(denied, match="permission denied"):
        _as_role(engine, "pii_steward", "select key from private.pseudonym_key")
