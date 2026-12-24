"""PHI Guard in Classify: counts into the reason, the suspected values kept for the review page; a suspect decides nothing."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deidlake" / "core"))

import classify  # noqa: E402

NAMES = ["Anna Berg", "Maria Lopez", "John Smith", "Eva Stone", "Omar Reed"]


def row(column, **kw):
    return {"database": "MY_DB", "schema": "MY_SCHEMA", "table": "MY_TABLE", "column": column, "data_type": "TEXT", "evidence": "values",
            "proposed": "", "status": "review", "source": "value", "reason": "only 5 distinct values",
            "distinct": 5, **kw}


def fake(values):
    return {v: "PHI_PRESENT" if v in NAMES or v.startswith("Seen") else "UNKNOWN" if v == "?" else "NO_PHI_PRESENT" for v in values}


SUSPECTS = {}


def run(rows, values, check=fake, times=1):
    counts = {c: v if isinstance(v, dict) else dict.fromkeys(v, times) for c, v in values.items()}
    SUSPECTS.clear()
    SUSPECTS.update({r["column"]: v for r, v in classify._guard(rows, {("MY_DB", "MY_SCHEMA", "MY_TABLE", c): v for c, v in counts.items()}, check)})
    return {r["column"]: r for r in rows}


def test_counts_and_no_proposals(capsys):
    note = "Seen by the doctor on the ward, a long made-up sentence without an end."
    out = run([row("A"), row("B"), row("C", proposed="free_text"), row("E", status="auto"), row("F", source="relation", proposed="id")],
              {"A": {**dict.fromkeys(NAMES, 300), "Mild": 1}, "B": ["Left arm", "Mild", "?"], "C": [note, "Mild"], "E": NAMES, "F": NAMES})
    assert out["A"]["proposed"] == "" and out["A"]["reason"].endswith("PHI Guard suspects 5 of 6 values, 0 of 1 rare ones")
    assert out["B"]["reason"].endswith("suspects 0 of 3 values, 0 of 3 rare ones, 1 not decided") and out["C"]["proposed"] == "free_text"
    assert all(out[c]["status"] == "review" for c in "ABC") and "PHI Guard" not in out["E"]["reason"] + out["F"]["reason"]
    assert set(SUSPECTS["A"]) == set(NAMES) and SUSPECTS["B"] == [] and SUSPECTS["C"] == [note] and set(SUSPECTS) == set("ABC")
    text = capsys.readouterr().out
    assert "3 text columns" in text and "suspects 6 of 11 values (55%)" in text and not any(v in text for v in NAMES + ["Left arm", note])


def test_suspects_are_kept_per_table_and_old_ones_go(tmp_path):
    r = row("A")
    classify._write_guard(str(tmp_path), [r], [(r, NAMES)])
    assert classify._read_tail(str(tmp_path), r, "guard") == {"A": NAMES}
    classify._write_guard(str(tmp_path), [{**r, "table": "OTHER"}], [])
    assert classify._read_tail(str(tmp_path), r, "guard") == {"A": NAMES}
    classify._write_guard(str(tmp_path), [r], [])
    assert classify._read_tail(str(tmp_path), r, "guard") == {}


def test_value_counts_take_the_largest_count():
    r = {"top": '[["Mild", 40], ["", 9], [null, 3]]'}
    assert classify._value_counts(r, [["Rare one", 1]], [["Mild", 2, 4], ["A longer one", 1, 12]]) == {"Mild": 40, "Rare one": 1, "A longer one": 1}


def test_plain_text():
    from deidlake.understand.phiguard import plain
    assert plain("<p>Mild&nbsp;pain</p> <br/>x < 5 and y > 3") == "Mild&nbsp;pain x < 5 and y > 3"
    assert plain("{\\rtf1 {\\fonttbl") == "" and plain("a\x00b  c") == "ab c"


def test_a_failed_model_changes_nothing():
    assert run([row("A")], {"A": NAMES}, lambda values: {})["A"] == row("A")


def test_checker_off_or_without_spark(tmp_path, monkeypatch):
    from deidlake.understand import phiguard
    cfg = {"license": str(tmp_path / "none.json"), "_home": str(tmp_path)}
    assert phiguard.checker({**cfg, "classify": {"phi_guard": False}})[1].startswith("switched off")
    monkeypatch.setattr(phiguard.importlib.util, "find_spec", lambda m: None)
    assert phiguard.checker(cfg)[0] is None and "not installed" in phiguard.checker(cfg)[1]
    monkeypatch.setattr(phiguard.importlib.util, "find_spec", lambda m: True)
    assert "no licence" in phiguard.checker(cfg)[1]


def test_switch_keeps_the_code_words(tmp_path):
    import yaml
    from deidlake import config as C
    p = tmp_path / "config.yaml"
    p.write_text("classify:\n  code_words: [CD, STS]\nscope: {}\n")
    assert C.phi_guard(yaml.safe_load(p.read_text()))
    C.set_classify(p, {"phi_guard": False})
    d = yaml.safe_load(p.read_text())
    assert not C.phi_guard(d) and C.code_words(d) == ["CD", "STS"]


def test_review_reads_the_counts_back():
    """the Review page's percent comes from the reason _guard wrote, also after "; other tables" """
    import review
    out = run([row("A", reason="x; other tables: none x2"), row("B")], {"A": {**dict.fromkeys(NAMES, 1), "Mild": 1, "Seen often": 70}, "B": ["?", "Mild"]})
    assert review.guard_of(out["A"]) == [6, 7, 5, 6] and review.guard_of(out["B"]) == [0, 2, 0, 2]
    assert review.guard_of(row("C")) is None


def test_few_values_without_a_suspect_become_none():
    words = ["Left Arm", "Right Arm", "Left Leg", "Right Leg", "Mild"]
    base = dict(distinct=5)
    out = run([row("BODY_AREA", **base), row("PHYSICIAN_PICK", **base), row("USERS_X", **base), row("FEW", distinct=3), row("PARTLY", distinct=9),
               row("LONG", **base, source="unknown"), row("OTHERS", **base, reason="x; other tables: id x1"), row("UNSURE", distinct=6),
               row("ONE_NAME", distinct=6)],
              {**dict.fromkeys(["BODY_AREA", "PHYSICIAN_PICK", "USERS_X", "PARTLY", "LONG", "OTHERS"], words), "FEW": words[:3],
               "UNSURE": words + ["?"], "ONE_NAME": words + [NAMES[0]]})
    assert {c for c, r in out.items() if r["status"] == "auto"} == {"BODY_AREA"}
    assert (out["BODY_AREA"]["proposed"], out["BODY_AREA"]["source"]) == ("", "PHI Guard")
