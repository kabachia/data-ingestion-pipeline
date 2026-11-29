from moringa_pipeline.migrations import discover


def test_migration_files_are_numbered_without_gaps():
    versions = [m.version for m in discover()]

    assert versions == list(range(1, len(versions) + 1))


def test_checksum_changes_when_sql_changes():
    first = discover()[0]
    edited = type(first)(first.version, first.filename, first.sql + "\n-- edit")

    assert edited.checksum != first.checksum
