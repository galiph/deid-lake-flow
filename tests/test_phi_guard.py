"""PHI Guard in Classify: counts into the reason, a proposal where most values hold PHI, never an automatic decision."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deidlake" / "core"))

import classify  # noqa: E402

NAMES = ["Anna Berg", "Maria Lopez", "John Smith", "Eva Stone", "Omar Reed"]


def row(column, **kw):
    return {"database": "MY_DB", "schema": "MY_SCHEMA", "table": "MY_TABLE", "column": column, "data_type": "TEXT", "evidence": "values",
            "proposed": "", "status": "review", "source": "value", "reason": "only 5 distinct values", **kw}


def fake(values):
    return {v: "PHI_PRESENT" if v in NAMES or v.startswith("Seen") else "UNKNOWN" if v == "?" else "NO_PHI_PRESENT" for v in values}


def run(rows, values, check=fake, times=1):
    counts = {c: v if isinstance(v, dict) else dict.fromkeys(v, times) for c, v in values.items()}
    classify._guard(rows, {("MY_DB", "MY_SCHEMA", "MY_TABLE", c): v for c, v in counts.items()}, check)
    return {r["column"]: r for r in rows}


def test_proposals_and_counts(capsys):
    notes = [f"Seen by the doctor on ward {i}, a long made-up sentence without an end." for i in range(5)]
    out = run([row("A"), row("B"), row("C"), row("D"), row("E", status="auto"), row("F", source="relation", proposed="id")],
              {"A": NAMES, "B": ["Left arm", "Mild", "?"], "C": notes, "D": ["Seen x", "Seen y", "Seen z", "Mild", "Left"], "E": NAMES, "F": NAMES})
    assert out["A"]["proposed"] == "name" and "PHI in 5 of 5 rare values, 5 of all 5 seen" in out["A"]["reason"]
    assert out["B"]["proposed"] == "" and out["B"]["reason"].endswith("PHI in 0 of 3 rare values, 0 of all 3 seen, 1 not decided")
    assert out["C"]["proposed"] == "free_text" and out["D"]["proposed"] == "masked"
    assert all(out[c]["status"] == "review" for c in "ABCD")
    assert "PHI Guard" not in out["E"]["reason"] + out["F"]["reason"] and out["F"]["proposed"] == "id"
    text = capsys.readouterr().out
    assert "4 text columns" in text and not any(v in text for v in NAMES + ["Left arm"] + notes)


def test_repeated_false_alarms_and_few_rare_values_propose_nothing():
    """a catalog text the model takes for PHI repeats in many rows; four rare values are too few"""
    out = run([row("ITEM_DESC"), row("FEW")], {"ITEM_DESC": {**{f"Seen in clinic {i}": 900 for i in range(9)}, **dict.fromkeys("abcde", 1)},
                                               "FEW": NAMES[:4]})
    assert out["ITEM_DESC"]["proposed"] == "" and "PHI in 0 of 5 rare values, 9 of all 14 seen" in out["ITEM_DESC"]["reason"]
    assert out["FEW"]["proposed"] == ""
    assert "0 of 0 rare values" in run([row("G")], {"G": NAMES}, times=50)["G"]["reason"]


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
    assert review.guard_of(out["A"]) == [5, 6, 6, 7] and review.guard_of(out["B"]) == [0, 2, 0, 2]
    assert review.guard_of(row("C")) is None
