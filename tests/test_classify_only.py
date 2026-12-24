"""Classify on some tables: their lines are written again as a full run would, the other tables' lines stay as they were."""
import csv
import json
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deidlake" / "core"))

import classify  # noqa: E402
import profiler  # noqa: E402


def profile(work, table, columns):
    rows = [{"database": "MY_DB", "schema": "MY_SCHEMA", "table": table, "column": c, "data_type": "TEXT", "position": i, "scanned": 500,
             "sampled": False, "non_null": 500, "distinct": len(vals), "len_min": 2, "len_max": 30, "len_avg": 9.0, "n_space": 400,
             "n_rtf": 0, **{f"n_{d}": 0 for d in profiler.DETECTORS}, "top": json.dumps([[v, 90] for v in vals]), "shapes": "[]"}
            for i, (c, vals) in enumerate(columns.items())]
    p = Path(profiler.profile_path(str(work), {"database": "MY_DB", "schema": "MY_SCHEMA", "table": table}))
    p.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=profiler.PROFILE_SCHEMA), p)


def lines(work):
    with open(work / "mapping" / "mapping_review.csv", newline="") as f:
        return {(r["table"], r["column"]): r for r in csv.DictReader(f)}


def test_only_some_tables(tmp_path, capsys):
    people = ["Anna Berg", "John Smith"]
    profile(tmp_path, "T_ONE", {"HANDLED_BY": people, "SHADE": ["Dark red", "Light blue"]})
    profile(tmp_path, "T_TWO", {"HANDLED_BY": people, "PLACE_X": ["Left Arm", "Right Arm"]})
    asked = []

    def check(values):
        asked.append(set(values))
        return {v: "NO_PHI_PRESENT" for v in values}

    classify.classify(str(tmp_path), text_check=check)
    full = lines(tmp_path)
    path = tmp_path / "mapping" / "mapping_review.csv"
    path.write_text(path.read_text().replace("T_TWO,PLACE_X", "T_TWO,PLACE_OLD").replace("T_ONE,SHADE", "T_ONE,SHADE_GONE"))
    capsys.readouterr()
    rows = classify.classify(str(tmp_path), text_check=check, only={"MY_DB.MY_SCHEMA": ["T_ONE"]})
    now, text = lines(tmp_path), capsys.readouterr().out
    assert {r["table"] for r in rows} == {"T_ONE"}
    assert set(now) == {("T_ONE", "HANDLED_BY"), ("T_ONE", "SHADE"), ("T_TWO", "HANDLED_BY"), ("T_TWO", "PLACE_OLD")}
    assert all(now[k] == full[k] for k in now if k in full)                     # the same decisions as the full run
    assert "Left Arm" in asked[0] and "Left Arm" not in asked[1]                # PHI Guard: the chosen table only
    assert "2 columns of the other tables stay" in text and "1 new columns, 1 gone" in text
    classify.classify(str(tmp_path), text_check=check)
    assert lines(tmp_path) == full
