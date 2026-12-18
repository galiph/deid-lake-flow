"""Catalog and profiles of a source that is not Snowflake, in the files the Snowflake steps write (Discover:
work/catalog/*.parquet, Profile: work/profile/<db>/<schema>/<table>.parquet), so that Classify, the review and the
understand steps work the same on any database.

The profile is made here from a sample of rows (every value read as text, on this machine): the same numbers the
Snowflake profile asks the warehouse for (non-null, distinct, most frequent values, lengths, value shapes, detector
hits). Import after deidlake.config.apply().
"""
from __future__ import annotations

import json
import os
import re

import pyarrow as pa
import pyarrow.parquet as pq

import discover    # core
import profiler    # core

SHAPE = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", "A" * 26 + "a" * 26 + "9" * 10)
DETECT = {d: re.compile(rx) for d, rx in profiler.DETECTORS.items()}


def _top(series, n):
    counts = series.value_counts()
    return json.dumps([[str(v), int(k)] for v, k in counts.head(n).items()])


def profile_frame(t: dict, cols: list[dict], df) -> list[dict]:
    """one profile row per column of a table from a sample of its rows (all text)"""
    out = []
    for c in cols:
        s = df[c["column"]].dropna().astype(str)
        p = {"database": t["database"], "schema": t["schema"], "table": t["table"], "column": c["column"],
             "data_type": c["data_type"], "position": c["position"], "scanned": len(df), "sampled": (t.get("rows") or 0) > len(df),
             "non_null": int(len(s))}
        if c["data_type"] not in profiler.COMPLEX_TYPES:
            cut = s.str.slice(0, profiler.TRUNCATE)
            p["distinct"] = int(cut.nunique())
            p["top"] = _top(cut, profiler.TOP_N)
        if c["data_type"] == "TEXT" and len(s):
            lens = s.str.len()
            p.update(len_min=int(lens.min()), len_max=int(lens.max()), len_avg=float(lens.mean()),
                     n_space=int(s.str.contains(" ", regex=False).sum()), n_rtf=int(s.str.startswith("{\\rtf").sum()),
                     shapes=_top(s.str.slice(0, 40).str.translate(SHAPE), profiler.SHAPE_N))
            for d, rx in DETECT.items():
                p[f"n_{d}"] = int(s.map(lambda v: bool(rx.fullmatch(v))).sum())
        out.append(p)
    return out


def scan(source, work_dir: str, keep, sample_rows: int = 100_000, say=print) -> tuple[int, int]:
    """catalog + profiles of every table keep() lets through; returns (tables, columns)"""
    tables, columns = source.catalog(keep)
    os.makedirs(os.path.join(work_dir, "catalog"), exist_ok=True)
    pq.write_table(pa.Table.from_pylist(tables, schema=discover.TABLE_SCHEMA), os.path.join(work_dir, "catalog", "tables.parquet"))
    pq.write_table(pa.Table.from_pylist(columns, schema=discover.COLUMN_SCHEMA), os.path.join(work_dir, "catalog", "columns.parquet"))
    say(f"catalog: {len(tables)} tables, {len(columns)} columns")
    by = {}
    for c in columns:
        by.setdefault((c["database"], c["schema"], c["table"]), []).append(c)
    for i, t in enumerate(tables, 1):
        key = (t["database"], t["schema"], t["table"])
        cols = by.get(key, [])
        print(f"{i}/{len(tables)} profile {'.'.join(key)}", flush=True)
        if not cols:
            continue
        df = source.sample(t, [c["column"] for c in cols], sample_rows)
        path = profiler.profile_path(work_dir, t)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pq.write_table(pa.Table.from_pylist(profile_frame(t, cols, df), schema=profiler.PROFILE_SCHEMA), path)
    return len(tables), len(columns)
