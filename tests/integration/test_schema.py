"""The warehouse schema enforces the model's rules itself, not only the pipeline code."""

from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from moringa_pipeline.migrations import MigrationError, discover, migrate

pytestmark = pytest.mark.integration

FACT_TABLES = ["fct_lead", "fct_application", "fct_payment", "fct_campaign_spend"]


def test_migrate_is_idempotent(test_engine):
    assert migrate(test_engine) == []

    with test_engine.connect() as conn:
        applied = conn.execute(text("select count(*) from ops.schema_migrations")).scalar_one()
    assert applied == len(discover())


def test_changed_migration_file_is_refused(test_engine):
    with test_engine.begin() as conn:
        original = conn.execute(
            text("select checksum from ops.schema_migrations where version = 1")
        ).scalar_one()
        conn.execute(text("update ops.schema_migrations set checksum = 'edited' where version = 1"))
    try:
        with pytest.raises(MigrationError, match="changed after it was applied"):
            migrate(test_engine)
    finally:
        with test_engine.begin() as conn:
            conn.execute(
                text("update ops.schema_migrations set checksum = :c where version = 1"),
                {"c": original},
            )


def test_older_code_runs_against_a_newer_schema(test_engine, caplog):
    """A rollback: the database has a migration the deployed code has never seen."""
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "insert into ops.schema_migrations (version, filename, checksum) "
                "values (999, 'V999__from_a_newer_release.sql', 'x')"
            )
        )
    try:
        assert migrate(test_engine) == []
        warning = [r for r in caplog.records if r.levelname == "WARNING"]
        assert warning and warning[0].unknown_versions == [999]
    finally:
        with test_engine.begin() as conn:
            conn.execute(text("delete from ops.schema_migrations where version = 999"))


def test_every_fact_table_states_its_grain(db):
    for table in FACT_TABLES:
        comment = db.execute(
            text("select obj_description(cast(:t as regclass), 'pg_class')"), {"t": f"dw.{table}"}
        ).scalar_one()
        assert comment and comment.startswith("Grain:"), table


def test_dim_date_covers_the_data_range(db):
    row = db.execute(
        text(
            "select calendar_date, year_month, day_of_week, is_weekend "
            "from dw.dim_date where date_key = 20260511"
        )
    ).one()

    assert row == (date(2026, 5, 11), "2026-05", 1, False)  # May 2026 intake starts on a Monday
    span = db.execute(text("select min(calendar_date), max(calendar_date) from dw.dim_date")).one()
    assert span == (date(2020, 1, 1), date(2030, 12, 31))


def _insert_program(conn, name, fee, valid_from, valid_to, is_current):
    conn.execute(
        text(
            "insert into dw.dim_program "
            "(program_lineage, program_name, fee_kes, valid_from, valid_to, is_current, _run_id) "
            "values ('software-engineering', :n, :f, :vf, :vt, :c, 'test-run')"
        ),
        {"n": name, "f": fee, "vf": valid_from, "vt": valid_to, "c": is_current},
    )


def test_program_scd2_picks_the_version_valid_on_a_date(db):
    _insert_program(db, "Software Engineering", 200000, "2025-01-01", "2026-03-01", False)
    _insert_program(db, "Full-Stack Software Engineering", 210000, "2026-03-01", "9999-12-31", True)

    lookup = text(
        "select program_name, fee_kes from dw.dim_program "
        "where program_lineage = 'software-engineering' "
        "and :d >= valid_from and :d < valid_to"
    )
    assert db.execute(lookup, {"d": "2026-02-28"}).one() == ("Software Engineering", 200000)
    assert db.execute(lookup, {"d": "2026-03-01"}).one() == (
        "Full-Stack Software Engineering",
        210000,
    )


def test_program_versions_cannot_overlap(db):
    _insert_program(db, "Software Engineering", 200000, "2025-01-01", "2026-03-01", False)

    with pytest.raises(IntegrityError, match="exclude|conflicting key"):
        _insert_program(db, "Overlapping name", 1, "2026-02-01", "2026-06-01", False)


def _seed_person_and_dates(conn):
    return conn.execute(
        text(
            "insert into dw.dim_person (identity_key, identity_type, email_normalised, _run_id) "
            "values ('email:a@x.example', 'email', 'a@x.example', 'test-run') returning person_key"
        )
    ).scalar_one()


def test_refund_must_be_negative(db):
    person_key = _seed_person_and_dates(db)
    insert = text(
        "insert into dw.fct_payment (transaction_id, has_matching_application, person_key, "
        "payment_date_key, payment_date, payment_type, amount_original, currency_original, "
        "fx_rate_to_kes, amount_kes, _source_row_hash, _run_id) "
        "values (:t, false, :p, 20260601, '2026-06-01', 'refund', :a, 'KES', 1, :a, "
        "'h', 'test-run')"
    )

    db.execute(insert, {"t": "T-1", "p": person_key, "a": -5000})  # a proper refund loads
    with pytest.raises(IntegrityError, match="check"):
        db.execute(insert, {"t": "T-2", "p": person_key, "a": 5000})


def test_withdrawn_application_counts_as_admitted(db):
    person_key = _seed_person_and_dates(db)
    _insert_program(db, "Software Engineering", 200000, "2025-01-01", "9999-12-31", True)
    program_key = db.execute(text("select program_key from dw.dim_program")).scalar_one()
    intake_key = db.execute(
        text(
            "insert into dw.dim_intake (intake_code, intake_name, start_date, _run_id) "
            "values ('2026-05', 'May 2026', '2026-05-11', 'test-run') returning intake_key"
        )
    ).scalar_one()

    flags = db.execute(
        text(
            "insert into dw.fct_application (application_id, has_matching_lead, person_key, "
            "program_key, intake_key, applied_date_key, applied_date, status, "
            "_source_row_hash, _run_id) "
            "values ('APP-1', false, :p, :prog, :i, 20260401, '2026-04-01', 'withdrawn', "
            "'h', 'test-run') returning is_admitted, is_enrolled"
        ),
        {"p": person_key, "prog": program_key, "i": intake_key},
    ).one()

    assert flags == (True, False)
