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
