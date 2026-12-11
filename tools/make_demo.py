"""A fake work dir to try the app without Snowflake or real data: a catalog and profiles of three invented tables
(MY_DB.MY_SCHEMA.PATIENT, ENCOUNTER, LAB_RESULT) whose values are made up here. Then run Classify (Run page) and the
review and tables pages have something to show.

    DEIDLAKE_HOME=/tmp/deid-demo python tools/make_demo.py      # then: DEIDLAKE_HOME=/tmp/deid-demo ./run.sh

It writes into the work dir of DEIDLAKE_HOME's config.yaml only; it stops if that work dir has a catalog already.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deidlake import config as C  # noqa: E402

cfg = C.load()
C.apply(cfg)
import discover  # noqa: E402
import profiler  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

work = Path(cfg["work_dir"])
if (work / "catalog" / "tables.parquet").exists() and "--force" not in sys.argv:
    sys.exit(f"{work} has a catalog already: not touched (--force writes over it)")
rnd = random.Random(7)
FIRST = ["Alex", "Sam", "Robin", "Kim", "Lee", "Jordan", "Casey", "Drew", "Avery", "Quinn"]
LAST = ["Roe", "Doe", "Smith", "Stone", "Lake", "Field", "Brook", "Hill", "Wood", "Marsh"]
DB, SCHEMA = "MY_DB", "MY_SCHEMA"


def date():
    return f"{rnd.randint(1940, 2020)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}"


def ts():
    return f"{date()} {rnd.randint(0, 23):02d}:{rnd.randint(0, 59):02d}:00"


# table -> rows, [(column, type, comment, value maker)]
TABLES = {
    "PATIENT": (1200, [
        ("PATIENT_ID", "NUMBER", "", lambda: str(rnd.randint(100000, 999999))),
        ("FIRST_NAME", "TEXT", "given name", lambda: rnd.choice(FIRST)),
        ("LAST_NAME", "TEXT", "", lambda: rnd.choice(LAST)),
        ("BIRTH_DT", "DATE", "", date),
        ("ZIP_CODE", "TEXT", "", lambda: f"{rnd.randint(10000, 99999)}"),
        ("STATUS_CD", "TEXT", "", lambda: rnd.choice(["A", "I", "P"])),
        ("PREFERRED_CONTACT", "TEXT", "", lambda: rnd.choice(["555-01%02d-%04d" % (rnd.randint(0, 99), rnd.randint(0, 9999)), "mail", "none"])),
    ]),
    "ENCOUNTER": (5400, [
        ("ENCOUNTER_ID", "NUMBER", "", lambda: str(rnd.randint(10**7, 10**8))),
        ("PATIENT_ID", "NUMBER", "", lambda: str(rnd.randint(100000, 999999))),
        ("ADMIT_DTTM", "TIMESTAMP_NTZ", "", ts),
        ("LOCATION", "TEXT", "unit of the stay", lambda: rnd.choice(["WARD 1", "WARD 2", "ER", "ICU"])),
        ("VISIT_TYPE", "TEXT", "", lambda: rnd.choice(["inpatient", "outpatient", "emergency"])),
        ("NOTE_TEXT", "TEXT", "free text note", lambda: f"Seen by Dr {rnd.choice(LAST)} on {date()}, stable."),
    ]),
    "LAB_RESULT": (20000, [
        ("RESULT_ID", "NUMBER", "", lambda: str(rnd.randint(10**8, 10**9))),
        ("ENCOUNTER_ID", "NUMBER", "", lambda: str(rnd.randint(10**7, 10**8))),
        ("RESULT_VALUE", "TEXT", "", lambda: f"{rnd.uniform(0, 200):.1f}"),
        ("UNITS", "TEXT", "", lambda: rnd.choice(["mg/dL", "mmol/L", "%"])),
        ("PERFORMED_DT", "DATE", "", date),
        ("ORDERING_PROVIDER", "TEXT", "", lambda: f"{rnd.choice(LAST)}, {rnd.choice(FIRST)}"),
    ]),
}
SHAPE = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", "A" * 26 + "a" * 26 + "9" * 10)


def counts(values):
    c = {}
    for v in values:
        c[v] = c.get(v, 0) + 1
    return sorted(c.items(), key=lambda kv: -kv[1])


tables, columns = [], []
for t, (n, cols) in TABLES.items():
    tables.append({"database": DB, "schema": SCHEMA, "table": t, "table_type": "BASE TABLE", "rows": n, "bytes": n * 80,
                   "simple_name": True, "deid_done": False})
    prof = []
    for i, (c, typ, comment, make) in enumerate(cols, 1):
        columns.append({"database": DB, "schema": SCHEMA, "table": t, "column": c, "position": i, "data_type": typ,
                        "max_length": None if typ != "TEXT" else 200, "comment": comment})
        vals = [make() for _ in range(min(n, 3000))]
        top = counts(vals)
        det = {d: sum(1 for v in vals if __import__("re").fullmatch(rx, v)) for d, rx in profiler.DETECTORS.items()}
        lens = [len(v) for v in vals]
        p = {"database": DB, "schema": SCHEMA, "table": t, "column": c, "data_type": typ, "position": i, "scanned": len(vals),
             "sampled": False, "non_null": len(vals), "distinct": len(top), "len_min": min(lens), "len_max": max(lens),
             "n_space": sum(" " in v for v in vals), "n_rtf": 0, **{f"n_{d}": k for d, k in det.items()},
             "len_avg": sum(lens) / len(lens), "top": json.dumps(top[:profiler.TOP_N]),
             "shapes": json.dumps(counts([v.translate(SHAPE) for v in vals])[:profiler.SHAPE_N])}
        prof.append(p)
    path = Path(profiler.profile_path(str(work), {"database": DB, "schema": SCHEMA, "table": t}))
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(prof, schema=profiler.PROFILE_SCHEMA), path)
(work / "catalog").mkdir(parents=True, exist_ok=True)
pq.write_table(pa.Table.from_pylist(tables, schema=discover.TABLE_SCHEMA), work / "catalog" / "tables.parquet")
pq.write_table(pa.Table.from_pylist(columns, schema=discover.COLUMN_SCHEMA), work / "catalog" / "columns.parquet")
print(f"fake catalog and profiles of {len(tables)} tables, {len(columns)} columns in {work}; now run Classify (Run page)")
