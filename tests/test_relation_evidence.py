"""What the relations say decides a column only when its own evidence is weak (classify.by_relation)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deidlake" / "core"))

import classify  # noqa: E402

UNKNOWN = ("", 0.3, "review", "unknown", "no rule")
NEAR_UNIQUE = ("id", 0.5, "review", "value", "numbers, almost unique")


def ev(kind):
    return {"kind": kind, "why": f"points to MY_TABLE.KEY ({kind})"}


def test_patient_and_visit_keys_are_identifiers():
    for kind in ("patient", "visit"):
        assert classify.by_relation(UNKNOWN, ev(kind))[:4] == ("id", 0.95, "auto", "relation")
        assert classify.by_relation(NEAR_UNIQUE, ev(kind))[:3] == ("id", 0.95, "auto")


def test_lookup_is_a_code():
    assert classify.by_relation(NEAR_UNIQUE, ev("lookup"))[:3] == ("", 0.85, "auto")


def test_staff_and_other_people_go_to_review():
    for kind in ("staff", "person"):
        assert classify.by_relation(UNKNOWN, ev(kind))[2:4] == ("review", "relation")


def test_strong_evidence_stays():
    masked = ("masked", 0.95, "auto", "masked", "every value is 0")
    phone = ("phone", 0.95, "auto", "value", "98% of values are phone numbers")
    name_rule = ("first_name", 0.9, "auto", "name", "FIRST_NAME")
    for d in (masked, phone, name_rule):
        assert classify.by_relation(d, ev("lookup")) == d
    assert classify.by_relation(UNKNOWN, None) == UNKNOWN


CODE = ("", 0.85, "auto", "value", "12 short codes")


def test_a_code_stays_a_code():
    assert classify.by_relation(CODE, ev("key"))[:3] == ("", 0.85, "auto")
    assert classify.by_relation(CODE, ev("staff")) == CODE
    few = ("", 0.4, "review", "value", "only 42 distinct values: 40 of the values seen are written like a person's name")
    assert classify.by_relation(few, ev("staff"))[:4] == ("id", 0.5, "review", "relation")    # waits for a person: a staff column?
    assert classify.by_relation(few, ev("person")) == few
    assert classify.by_relation(CODE, ev("person")) == CODE


def test_a_code_inside_the_patient_key_needs_the_name():
    assert classify.by_relation(CODE, ev("patient"))[:3] == ("id", 0.5, "review")
    assert classify.by_relation(CODE, dict(ev("patient"), hint=2))[:3] == ("id", 0.95, "auto")


def test_another_tables_key_only_adds_to_the_reason():
    out = classify.by_relation(NEAR_UNIQUE, ev("key"))
    assert out[:4] == NEAR_UNIQUE[:4] and "points to MY_TABLE.KEY" in out[4]
