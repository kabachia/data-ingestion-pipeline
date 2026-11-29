"""Reading source CSVs: values come through untouched, and broken files are refused."""

import pytest

from moringa_pipeline.extract import ExtractError, read_records

COLUMNS = ["lead_id", "email", "phone"]


def _write(tmp_path, content, encoding="utf-8"):
    path = tmp_path / "leads.csv"
    path.write_text(content, encoding=encoding)
    return path


def test_values_are_kept_exactly_as_in_the_file(tmp_path):
    path = _write(tmp_path, "lead_id,email,phone\nL-1, A@X.example ,0712345678\nL-2,,\n")

    records = list(read_records(path, COLUMNS))

    # No trimming, leading zeros kept, empty fields stay empty strings.
    assert records == [(2, ["L-1", " A@X.example ", "0712345678"]), (3, ["L-2", "", ""])]


def test_columns_are_matched_by_name_not_position(tmp_path):
    path = _write(tmp_path, "phone,lead_id,email\n0712,L-1,a@x.example\n")

    assert list(read_records(path, COLUMNS)) == [(2, ["L-1", "a@x.example", "0712"])]


def test_quoted_fields_and_byte_order_mark(tmp_path):
    path = _write(
        tmp_path,
        'lead_id,email,phone\nL-1,"smith, j@x.example","+254 700 1"\n',
        encoding="utf-8-sig",
    )

    assert list(read_records(path, COLUMNS)) == [(2, ["L-1", "smith, j@x.example", "+254 700 1"])]


def test_blank_lines_are_skipped_but_numbering_follows_the_file(tmp_path):
    path = _write(tmp_path, "lead_id,email,phone\nL-1,a,1\n\nL-2,b,2\n")

    assert [n for n, _ in read_records(path, COLUMNS)] == [2, 4]


@pytest.mark.parametrize(
    "header",
    ["lead_id,email", "lead_id,email,phone,extra", "lead_id,email,email"],
    ids=["missing column", "unexpected column", "duplicate column"],
)
def test_header_must_match_configured_columns(tmp_path, header):
    path = _write(tmp_path, header + "\n")

    with pytest.raises(ExtractError, match="header does not match"):
        list(read_records(path, COLUMNS))


def test_record_with_wrong_field_count_stops_the_file(tmp_path):
    path = _write(tmp_path, "lead_id,email,phone\nL-1,a,1\nL-2,b\n")

    with pytest.raises(ExtractError, match="record 3 has 2 fields, expected 3"):
        list(read_records(path, COLUMNS))


def test_empty_file_is_refused(tmp_path):
    path = _write(tmp_path, "")

    with pytest.raises(ExtractError, match="file is empty"):
        list(read_records(path, COLUMNS))
