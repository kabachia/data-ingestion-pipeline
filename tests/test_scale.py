import csv

from moringa_pipeline.scale import _suffix_email, _vary_phone, scale_extracts
from moringa_pipeline.transform.normalise import normalise_email, normalise_phone
from tests.integration.test_pipeline import FIXTURE


def test_copies_get_new_people_but_keep_their_quirks():
    assert _suffix_email("Rose+promo@X.example", 7) == "Rose.s7+promo@X.example"
    assert _suffix_email("Rose+promo@X.example", 0) == "Rose+promo@X.example"
    assert _suffix_email("", 7) == ""
    assert _vary_phone("0712 345 678", 7) == "0712 007 678"
    assert _vary_phone("+254 712 345678", 12) == "+254 712 012678"
    # Still valid after normalising, and different from the original person.
    assert normalise_phone(_vary_phone("0712-345-678", 3)) == "+254712003678"
    assert normalise_email(_suffix_email("ROSE+web@X.EXAMPLE", 3)) == "rose.s3@x.example"


def test_scaling_multiplies_extracts_and_keeps_keys_unique(tmp_path):
    written = scale_extracts(FIXTURE, tmp_path, factor=3)

    assert written["leads"] == 6 * 3 and written["payments"] == 5 * 3
    assert written["intakes"] == 3  # reference tables are copied once
    with open(tmp_path / "leads.csv", newline="") as fh:
        ids = [r["lead_id"] for r in csv.DictReader(fh)]
    assert len(ids) == len(set(ids))
    assert ids[:2] == ["L-1", "L-2"] and "L-1-S002" in ids
    with open(tmp_path / "payments.csv", newline="") as fh:
        payments = list(csv.DictReader(fh))
    # Seeded problems survive the copy: the duplicate T-1 and the blank application ID.
    assert [p["transaction_id"] for p in payments].count("T-1-S001") == 2
    assert [p["application_id"] for p in payments if p["transaction_id"] == "T-4-S002"] == [""]
