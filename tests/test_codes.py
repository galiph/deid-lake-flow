"""Codes: a code word in the name, or values written like codes, and no value written like a person's name."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deidlake" / "core"))

import classify  # noqa: E402


def row(column, values, dtype="TEXT"):
    top = [[v, 10] for v in values]
    return {"database": "MY_DB", "schema": "MY_SCHEMA", "table": "MY_TABLE", "column": column, "data_type": dtype,
            "scanned": 500, "non_null": 500, "distinct": len(values), "top": json.dumps(top), "shapes": "[]",
            "len_avg": 9.0, "len_max": max(len(v) for v in values), "len_min": 1, "n_space": 5, "n_rtf": 0, "n_number": 0,
            "n_date": 0, "n_timestamp": 0, "n_time": 0, "n_email": 0, "n_ssn": 0, "n_phone": 0, "n_zip": 0}


def decide(r, longest=None):
    classify.LEARNED = {}
    return classify.decide(r, "", None, longest)


def test_code_word_and_category_phrases():
    p, _, status, _, reason = decide(row("VISIT_STATUS_DESC", ["Not Started", "In Progress", "Completed", "Off Study"]))
    assert (p, status) == ("", "auto") and "STATUS" in reason


def test_code_word_but_a_name_among_the_values():
    p, _, status, _, reason = decide(row("REVIEWER_TYPE", ["Primary Reviewer", "Other"]), longest=[["Maria Lopez", 1, 11]])
    assert status == "review" and "person's name" in reason


def test_values_written_like_codes_without_a_code_word():
    assert decide(row("RESULT_TXT", ["Grade 2 toxicity noted", "Not evaluable at this time", "N/A"]))[2] == "auto"


def test_title_case_pairs_stay_in_review_without_a_code_word():
    assert decide(row("ASSIGNED_TO", ["Anna Berg", "John Smith"]))[2] == "review"


def test_config_words_replace_the_defaults():
    old = classify.CODE_WORDS
    try:
        classify.CODE_WORDS = {"STS"}
        assert classify.code_word("VISIT_STS") == "STS" and classify.code_word("VISIT_STATUS") is None
    finally:
        classify.CODE_WORDS = old


def test_few_values_take_the_same_name_elsewhere():
    rows = [{"column": "ARM_CD", "status": "auto", "source": "value", "proposed": "", "reason": "x"},
            {"column": "ARM_CD", "status": "review", "source": "unknown", "proposed": "", "reason": "only 3 values: too little to decide"},
            {"column": "SITE_NAME_X", "status": "review", "source": "unknown", "proposed": "", "reason": "only 2 values: too little to decide"}]
    classify._few_values(rows)
    assert rows[1]["status"] == "auto" and "1 other table" in rows[1]["reason"]
    assert rows[2]["status"] == "review"


def test_config_writes_code_words(tmp_path):
    from deidlake import config as C
    p = tmp_path / "config.yaml"
    p.write_text("work_dir: work\nclassify:\n  code_words: [CD]\nscope: {}\n")
    C.set_classify(p, {"code_words": ["cd", "STS", "TYP"]})
    import yaml
    d = yaml.safe_load(p.read_text())
    assert d["classify"]["code_words"] == ["CD", "STS", "TYP"] and d["scope"] == {} and C.code_words(d) == ["CD", "STS", "TYP"]
    import pytest
    with pytest.raises(ValueError):
        C.set_classify(p, {"code_words": ["BAD WORD"]})


def test_empty_tables_date_and_id_names_are_auto(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    cat = tmp_path / "catalog"
    cat.mkdir()
    pq.write_table(pa.Table.from_pylist([{"database": "MY_DB", "schema": "MY_SCHEMA", "table": "MY_TABLE", "rows": 0}]), cat / "tables.parquet")
    cols = [("VISIT_ID", "NUMBER"), ("START_DATE", "TEXT"), ("ARM_TYPE", "TEXT"), ("NOTE_X", "TEXT")]
    pq.write_table(pa.Table.from_pylist([{"database": "MY_DB", "schema": "MY_SCHEMA", "table": "MY_TABLE", "column": c, "data_type": t,
                                          "position": i} for i, (c, t) in enumerate(cols)]), cat / "columns.parquet")
    out = {r["column"]: r for r in classify._empty_tables(str(tmp_path), [], {}, None, lambda s, t, d=None: True)}
    assert (out["VISIT_ID"]["proposed"], out["VISIT_ID"]["status"]) == ("id", "auto")
    assert out["START_DATE"]["status"] == "auto" and out["START_DATE"]["proposed"] in ("date", "timestamp")
    assert (out["ARM_TYPE"]["proposed"], out["ARM_TYPE"]["status"]) == ("", "auto")
    assert out["NOTE_X"]["status"] == "review"


def test_identifier_in_the_name():
    from rules import name_rule
    assert name_rule("PERSON_IDENTIFIER")[0] == "id" and name_rule("IDENTIFIER_TYPE")[0] == "" and name_rule("RECORD_NBR")[0] == "id"
    assert name_rule("IDENTIFIER_SOURCE_NAME")[0] == ""


def test_long_numbers_with_a_prefix_look_like_an_identifier():
    r = {**row("REF_X", ["AB-001"]), "non_null": 5000, "distinct": 4000, "len_max": 15, "n_number": 2000}
    shapes = lambda *s: json.dumps([[x, n] for x, n in s])
    got = decide({**r, "shapes": shapes(("AAAA-999999999", 2500), ("999999999", 2000), ("A-A 99999999", 300))})
    assert got[0] == "id" and got[2] == "review" and "prefix" in got[4]
    assert decide({**r, "shapes": shapes(("A99.9", 3000), ("A99999", 2000))})[0] == ""          # diagnosis and procedure codes
    assert decide({**r, "distinct": 300, "shapes": shapes(("AAAA-999999999", 5000))})[0] == ""   # few values: not one per person
