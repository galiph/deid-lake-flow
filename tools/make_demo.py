"""A fake database to try the app without real data: a DuckDB file of invented tables whose values are made up here,
and the app home's config.yaml pointed at it (source: duckdb). Then its catalog and profiles are written (as the Scan
step would), so the Understand, Run, Review and Tables pages have something to show at once.

    DEIDLAKE_HOME=/tmp/deid-demo python tools/make_demo.py      # then: DEIDLAKE_HOME=/tmp/deid-demo ./run.sh

The tables (MY_DB.MY_SCHEMA):
    PATIENT       one row per person (names, birth date, ...)
    ENCOUNTER     visits: PATIENT_ID -> PATIENT, DEPT_CD -> DEPT (no key declared: found from names and values)
    LAB_RESULT    results: ENCOUNTER_ID -> ENCOUNTER (a declared foreign key); its PATIENT_ID is not a patient id
                  at all (the name misleads: the values say so)
    DEPT          a code list
    T_0412        names that say nothing: its C2 holds patient ids (only the values can tell)

It writes into DEIDLAKE_HOME only; it stops if the work dir has a catalog already (--force writes over it).
"""
from __future__ import annotations

import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deidlake import config as C  # noqa: E402

cfg = C.load()
work = Path(cfg["work_dir"])
if (work / "catalog" / "tables.parquet").exists() and "--force" not in sys.argv:
    sys.exit(f"{work} has a catalog already: not touched (--force writes over it)")

import duckdb  # noqa: E402
import pandas as pd  # noqa: E402

rnd = random.Random(7)
FIRST = ["Alex", "Sam", "Robin", "Kim", "Lee", "Jordan", "Casey", "Drew", "Avery", "Quinn"]
LAST = ["Roe", "Doe", "Smith", "Stone", "Lake", "Field", "Brook", "Hill", "Wood", "Marsh"]
DB, SCHEMA = "MY_DB", "MY_SCHEMA"


def date():
    return f"{rnd.randint(1940, 2020)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}"


def ts():
    return f"{date()} {rnd.randint(0, 23):02d}:{rnd.randint(0, 59):02d}:00"


patients = rnd.sample(range(100000, 999999), 1200)
depts = [f"D{i:02d}" for i in range(1, 26)]
encounters = rnd.sample(range(10**7, 10**8), 5400)
data = {
    "DEPT": pd.DataFrame({"DEPT_CD": depts, "DEPT_NAME": [f"Department {i}" for i in range(1, 26)]}),
    "PATIENT": pd.DataFrame({
        "PATIENT_ID": patients,
        "FIRST_NAME": [rnd.choice(FIRST) for _ in patients],
        "LAST_NAME": [rnd.choice(LAST) for _ in patients],
        "BIRTH_DT": [date() for _ in patients],
        "ZIP_CODE": [f"{rnd.randint(10000, 99999)}" for _ in patients],
        "STATUS_CD": [rnd.choice(["A", "I", "P"]) for _ in patients],
        "PREFERRED_CONTACT": [rnd.choice(["555-01%02d-%04d" % (rnd.randint(0, 99), rnd.randint(0, 9999)), "mail", "none"]) for _ in patients]}),
    "ENCOUNTER": pd.DataFrame({
        "ENCOUNTER_ID": encounters,
        "PATIENT_ID": [rnd.choice(patients) for _ in encounters],
        "DEPT_CD": [rnd.choice(depts) for _ in encounters],
        "ADMIT_DTTM": [ts() for _ in encounters],
        "LOCATION": [rnd.choice(["WARD 1", "WARD 2", "ER", "ICU"]) for _ in encounters],
        "VISIT_TYPE": [rnd.choice(["inpatient", "outpatient", "emergency"]) for _ in encounters],
        "NOTE_TEXT": [f"Seen by Dr {rnd.choice(LAST)} on {date()}, stable." for _ in encounters]}),
    "LAB_RESULT": pd.DataFrame({
        "RESULT_ID": rnd.sample(range(10**8, 10**9), 20000),
        "ENCOUNTER_ID": [rnd.choice(encounters) for _ in range(20000)],
        "PATIENT_ID": [rnd.randint(100000, 999999) for _ in range(20000)],
        "RESULT_VALUE": [f"{rnd.uniform(0, 200):.1f}" for _ in range(20000)],
        "UNITS": [rnd.choice(["mg/dL", "mmol/L", "%"]) for _ in range(20000)],
        "PERFORMED_DT": [date() for _ in range(20000)],
        "ORDERING_PROVIDER": [f"{rnd.choice(LAST)}, {rnd.choice(FIRST)}" for _ in range(20000)]}),
    "T_0412": pd.DataFrame({
        "C1": range(1, 3001),
        "C2": [rnd.choice(patients) for _ in range(3000)],
        "C3": [date() for _ in range(3000)],
        "C4": [rnd.choice(["X1", "X2", "X3", "X4"]) for _ in range(3000)]}),
}
DDL = {
    "DEPT": "DEPT_CD VARCHAR PRIMARY KEY, DEPT_NAME VARCHAR",
    "PATIENT": "PATIENT_ID INTEGER, FIRST_NAME VARCHAR, LAST_NAME VARCHAR, BIRTH_DT DATE, ZIP_CODE VARCHAR, STATUS_CD VARCHAR, "
               "PREFERRED_CONTACT VARCHAR",
    "ENCOUNTER": "ENCOUNTER_ID BIGINT PRIMARY KEY, PATIENT_ID INTEGER, DEPT_CD VARCHAR, ADMIT_DTTM TIMESTAMP, LOCATION VARCHAR, "
                 "VISIT_TYPE VARCHAR, NOTE_TEXT VARCHAR",
    "LAB_RESULT": "RESULT_ID BIGINT, ENCOUNTER_ID BIGINT REFERENCES " + SCHEMA + ".ENCOUNTER(ENCOUNTER_ID), PATIENT_ID INTEGER, "
                  "RESULT_VALUE VARCHAR, UNITS VARCHAR, PERFORMED_DT DATE, ORDERING_PROVIDER VARCHAR",
    "T_0412": "C1 INTEGER, C2 INTEGER, C3 DATE, C4 VARCHAR",
}

path = Path(cfg["_home"]) / "demo" / f"{DB}.duckdb"
path.parent.mkdir(parents=True, exist_ok=True)
path.unlink(missing_ok=True)
con = duckdb.connect(str(path))
con.execute(f"CREATE SCHEMA {SCHEMA}")
for name in ("DEPT", "PATIENT", "ENCOUNTER", "LAB_RESULT", "T_0412"):
    con.register("frame", data[name])
    con.execute(f"CREATE TABLE {SCHEMA}.{name} ({DDL[name]})")
    con.execute(f"INSERT INTO {SCHEMA}.{name} SELECT * FROM frame")
    con.unregister("frame")
con.execute(f"COMMENT ON COLUMN {SCHEMA}.PATIENT.FIRST_NAME IS 'given name'")
con.execute(f"COMMENT ON COLUMN {SCHEMA}.ENCOUNTER.NOTE_TEXT IS 'free text note'")
con.close()

# the app home's config.yaml: read this database
cfg_path = Path(cfg["_path"])
text = cfg_path.read_text()
text = re.sub(r"(?m)^(  kind:) *snowflake\b", r"\1 duckdb", text, count=1)
text = re.sub(r'(?m)^(  path:) *""', rf"\1 {path}", text, count=1)
cfg_path.write_text(text)
cfg = C.load(cfg_path)
C.apply(cfg)

from deidlake.understand import source  # noqa: E402

src = source.open_source(cfg)                      # Discover and Profile, as on any database
tables, columns = src.discover(cfg["work_dir"], C.scope(cfg), say=lambda *a: None)
src.profile(cfg["work_dir"], C.scope(cfg), say=lambda *a: None)
src.close()
n_tables, n_columns = len(tables), len(columns)
print(f"fake database {path} ({n_tables} tables, {n_columns} columns), its catalog and profiles in {work}; "
      "now run Classify and Relations (Run page)")
