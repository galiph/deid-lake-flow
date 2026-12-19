"""The files of the understand steps, all under <work_dir>/understand/:

    overlap_cache.json  the value tests made so far: two counts per column pair (no value), reused by the next run
    relations.json    what the Relations step found: every relation with its evidence (relations.py) and the graph
                      read from them (graph.py); written again by each run
    decisions.json    what a person said about it, kept across runs: relations confirmed / rejected / drawn by hand, the patient and
                      visit roots, a role and a description per table, a meaning per column

And the catalog and profiles they start from (the Discover / Profile steps, or scan.py), read here.
"""
from __future__ import annotations

import glob
import json
import os
import tempfile

import pyarrow.parquet as pq

DEFAULTS = {
    "sample_rows": 100_000,     # rows read per table for the profile of a non-Snowflake source
    "min_values": 20,           # a column with fewer non-null values says nothing about keys
    "min_distinct": 20,         # a column with fewer distinct values is a code, not a key (values match by chance)
    "unique": 0.97,             # distinct / non-null from which a column can be a key that others point to
                                # (not 1: the Snowflake profile counts distinct values approximately)
    "min_containment": 0.9,     # share of a column's distinct values found in the key column: a relation
    "overlap_values": 5000,     # distinct values of the child column tried against the key
    "max_pairs": 3000,          # value overlap tests per run (the ones with a name hint first)
    "words": {
        "key_suffix": ["ID", "KEY", "SK", "NBR", "NUM", "NUMBER", "NO", "CD", "CODE", "REF", "FK"],
        "patient": ["PERSON", "PATIENT", "PAT", "MRN", "EMPI", "MEMBER", "SUBJECT", "CLIENT", "RESIDENT"],
        "visit": ["ENCOUNTER", "ENC", "VISIT", "ADMISSION", "ADMIT", "EPISODE", "STAY", "CASE"],
        "person_entities": ["name", "first_name", "last_name", "middle_name", "phone", "email", "address", "zip"],
    },
}


def settings(cfg: dict) -> dict:
    """config.yaml `understand`, over the defaults"""
    u = dict(DEFAULTS, **{k: v for k, v in (cfg.get("understand") or {}).items() if k != "words"})
    u["words"] = {**DEFAULTS["words"], **((cfg.get("understand") or {}).get("words") or {})}
    u["words"] = {k: [str(w) for w in v] for k, v in u["words"].items()}
    return u


def folder(work_dir: str) -> str:
    return os.path.join(work_dir, "understand")


def _read(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path: str, value) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, indent=1)
    os.replace(tmp, path)


def relations(work_dir: str) -> dict | None:
    return _read(os.path.join(folder(work_dir), "relations.json"), None)


def save_relations(work_dir: str, data: dict) -> None:
    _write(os.path.join(folder(work_dir), "relations.json"), data)


def overlap_cache(work_dir: str) -> dict:
    """{key: {"tried": n, "hit": n}}: the value tests already made (two counts each), so a new run tests only new pairs"""
    return _read(os.path.join(folder(work_dir), "overlap_cache.json"), {})


def save_overlap_cache(work_dir: str, data: dict) -> None:
    _write(os.path.join(folder(work_dir), "overlap_cache.json"), data)


def survey(work_dir: str) -> dict | None:
    """what the role sees: {made, rows: [{database, schema, tables, views, rows, bytes, error}]}"""
    return _read(os.path.join(folder(work_dir), "survey.json"), None)


def save_survey(work_dir: str, data: dict) -> None:
    _write(os.path.join(folder(work_dir), "survey.json"), data)


def decisions(work_dir: str) -> dict:
    d = _read(os.path.join(folder(work_dir), "decisions.json"), {})
    for k in ("relations", "roots", "tables", "columns", "added"):
        d.setdefault(k, {})
    return d


def all_relations(work_dir: str, dec: dict | None = None) -> list[dict]:
    """the relations Find relations found, and the ones a person drew (decisions.json "added"), which survive a new run"""
    dec = decisions(work_dir) if dec is None else dec
    found = (relations(work_dir) or {}).get("relations", [])
    have = {r["id"] for r in found}
    return found + [dict(r, best=True) for k, r in dec.get("added", {}).items() if k not in have]


def save_decisions(work_dir: str, d: dict) -> None:
    _write(os.path.join(folder(work_dir), "decisions.json"), d)


def tkey(db, schema, table) -> str:
    return f"{db}.{schema}.{table}"


def catalog(work_dir: str) -> tuple[list[dict], list[dict], dict]:
    """(tables, columns, profiles {(db, schema, table, column): profile row}) from the work dir"""
    cat = os.path.join(work_dir, "catalog")
    if not os.path.exists(os.path.join(cat, "tables.parquet")):
        return [], [], {}
    tables = pq.read_table(os.path.join(cat, "tables.parquet")).to_pylist()
    columns = pq.read_table(os.path.join(cat, "columns.parquet")).to_pylist()
    profiles = {}
    for path in glob.glob(os.path.join(work_dir, "profile", "*", "*", "*.parquet")):
        try:
            for r in pq.read_table(path).to_pylist():
                profiles[(r["database"], r["schema"], r["table"], r["column"])] = r
        except Exception:
            continue
    return tables, columns, profiles
