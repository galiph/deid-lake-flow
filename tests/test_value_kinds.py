"""Strong value evidence from the shapes of the values (classify.STRONG_SHAPES, weak_kind), on made-up profile rows."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deidlake" / "core"))

import classify  # noqa: E402


def row(column, shapes, top=None, dtype="TEXT"):
    nn = sum(n for _, n in shapes)
    return {"database": "MY_DB", "schema": "MY_SCHEMA", "table": "MY_TABLE", "column": column, "data_type": dtype,
            "scanned": nn, "non_null": nn, "distinct": nn, "top": json.dumps(top or [["v", 1]]), "shapes": json.dumps(shapes),
            "len_avg": 12.0, "len_max": 20, "len_min": 5, "n_space": 0, "n_rtf": 0, "n_number": 0, "n_date": 0,
            "n_timestamp": 0, "n_time": 0, "n_email": 0, "n_ssn": 0, "n_phone": 0, "n_zip": 0}


def decide(r):
    classify.LEARNED = {}
    return classify.decide(r)


def test_shapes_alone():
    cases = [([["(999) 999-9999", 60], ["999-999-9999", 40]], "phone"),
             ([["aaaa.aaaa@aaaa.aaa", 100]], "email"),
             ([["999-99-9999", 100]], "id"),
             ([["aaaaa://aaa.aaaa.aaa/aaaa", 100]], "masked"),
             ([["999.999.9.99", 50], ["99.9.999.999", 50]], "masked"),
             ([["9/99/9999", 70], ["99/99/9999", 30]], "date"),
             ([["99-AAA-9999", 100]], "date"),
             ([["Aaa 99, 9999 9:99 AA", 100]], "timestamp")]
    for shapes, entity in cases:
        proposed, _, status, _, reason = decide(row("SOME_COLUMN", shapes))
        assert (proposed, status) == (entity, "auto"), (shapes, proposed, reason)


def test_plain_digits_need_the_name():
    ten = [["9999999999", 100]]
    assert decide(row("SOME_COLUMN", ten))[0] != "phone"
    assert decide(row("FAX", ten))[:3] == ("phone", 0.95, "auto")
    assert decide(row("PATIENT_SSN", [["999999999", 100]]))[0] == "id"
    assert decide(row("ZIP", [["99999", 100]]))[0] == "zip"
    dates = row("ADMIT_DT", [["99999999", 100]], top=[["20240131", 3], ["19991201", 2]], dtype="NUMBER")
    assert decide(dates)[0] == "date"
    not_dates = row("ADMIT_DT", [["99999999", 100]], top=[["12345678", 3]], dtype="NUMBER")
    assert decide(not_dates)[2] == "review"


def test_mixed_goes_to_review():
    proposed, _, status, _, reason = decide(row("CONTACT_INFO", [["999-999-9999", 70], ["Aaaa Aaaa", 30]]))
    assert (proposed, status) == ("phone", "review") and "70%" in reason


def test_versions_are_not_dates():
    assert decide(row("APP_VERSION", [["99.9.99", 100]]))[0] != "date"
