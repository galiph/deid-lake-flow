"""Masking found in many shapes (deidlake/core/masking.py, classify.decide), on made-up profile rows."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deidlake" / "core"))

import classify  # noqa: E402
import masking  # noqa: E402
from rules import name_rule  # noqa: E402


def row(column, top, non_null=None, distinct=None, table="MY_TABLE", dtype="TEXT", shapes=None):
    nn = non_null if non_null is not None else sum(n for _, n in top)
    return {"database": "MY_DB", "schema": "MY_SCHEMA", "table": table, "column": column, "data_type": dtype,
            "scanned": nn, "non_null": nn, "distinct": distinct if distinct is not None else len(top),
            "top": json.dumps(top), "shapes": json.dumps(shapes or []), "len_avg": 8.0, "len_max": 20, "len_min": 1,
            "n_space": 0, "n_rtf": 0, "n_number": 0, "n_date": 0, "n_timestamp": 0, "n_time": 0, "n_email": 0,
            "n_ssn": 0, "n_phone": 0, "n_zip": 0}


def test_patterns():
    for v in ["*****", "XXX-XX-1234", "[NAME]", "<<PATIENT>>", "[Patient Name]", "{DOB}", "REDACTED", "Name Redacted", "J*** D**", "****1234"]:
        assert masking.pattern(v), v
    for v in ["XL", "X", "N/A", "ICU", "<None>", "(blank)", "Private", "Confidential", "PRIVATE ROOM", "2024-01-01",
              "[Required]", "<Select>", "[Click to edit]", "(optional)"]:
        assert masking.pattern(v) is None, v


def test_other_ways_of_hiding_are_masked():
    classify.LEARNED = {}
    for top in ([["XXX-XX-1234", 400]], [["[NAME]", 300], ["[REDACTED]", 100]], [["Name Redacted", 500]]):
        r = row("LAST_NAME", top)
        assert classify.evidence(r) == "masked"
        proposed, _, status, source, _ = classify.decide(r)
        assert (proposed, status, source) == ("last_name", "auto", "masked")


def test_partly_masked_goes_to_review():
    classify.LEARNED = {}
    r = row("CONTACT_NAME", [["*****", 300], ["A real looking value", 5]] + [[f"v{i}", 1] for i in range(195)], distinct=197)
    assert classify.evidence(r) == "partly"
    proposed, _, status, _, reason = classify.decide(r)
    assert status == "review" and "hidden" in reason


def test_a_stand_in_of_this_copy_is_learned():
    # the copy writes "ZZZZ" in every PHI-named column, in two tables; a constant in a column that says nothing of PHI
    # (a source system) is not a stand-in
    rows = [row("FIRST_NAME", [["ZZZZ", 50]], table="MY_TABLE"), row("CITY", [["ZZZZ", 80]], table="MY_TABLE"),
            row("PHONE", [["ZZZZ", 90]], table="OTHER_TABLE"), row("SOURCE", [["SYSTEM_A", 99]], table="OTHER_TABLE"),
            row("LOAD_FLAG", [["Y", 99]], table="OTHER_TABLE")]
    learned = masking.learn(rows, lambda c: name_rule(c)[0])
    assert set(learned) == {"ZZZZ"}
    classify.LEARNED = learned
    r = row("ADDRESS1", [["ZZZZ", 70]], table="THIRD_TABLE")
    assert classify.evidence(r) == "masked"
    assert classify.evidence(rows[3]) == "values"


def test_tokens_are_masked():
    classify.LEARNED = {}
    top = [[f"{i:064x}", 1] for i in range(25)]
    r = row("MRN", top, non_null=1000, distinct=1000)
    assert classify.evidence(r) == "masked"


def test_nulls_and_codes_are_not_masks():
    classify.LEARNED = {}
    assert classify.evidence(row("STATUS_CD", [["A", 500], ["B", 300], ["X", 20]])) == "values"


def test_a_real_constant_is_not_a_stand_in():
    # every row of one state: STATE is MA in two tables; one kind of PHI only, so a real value
    rows = [row("STATE", [["MA", 50]], table="MY_TABLE"), row("STATE", [["MA", 80]], table="OTHER_TABLE")]
    assert masking.learn(rows, lambda c: name_rule(c)[0]) == {}


def test_labels_in_brackets_are_not_partly_masked():
    # a tooltip column: a few labels, some of them name a field in brackets
    classify.LEARNED = {}
    r = row("FIELD_TOOLTIP", [["[Patient Name]", 300], ["[Required]", 200], ["Click to edit", 300]])
    assert classify.evidence(r) == "values"
