"""Discover and Profile written once for every database (Snowflake keeps the original tool's, see source.py).

The files are the ones the Snowflake steps write, so Classify, the review and the understand steps read them the same
way whatever the database:
    work/catalog/tables.parquet, columns.parquet              Discover
    work/profile/<db>/<schema>/<table>.parquet                 Profile, one row per column

The profile is counted inside the database, as on Snowflake: one aggregate query per table (per 40 columns), one query
per column for its most frequent values and one for its value shapes. Only counts and the most frequent values come
back; no table is read on this machine. A table larger than sample_rows is sampled the way its database can (tail and longest: deidlake/understand/rare.py). The SQL is
built from the pieces of dialect.py only; what a database cannot count (regular expressions, value shapes) stays empty.
Import after deidlake.config.apply().
"""
from __future__ import annotations

import json
import os
import time

import pyarrow as pa
import pyarrow.parquet as pq

import discover    # core: the catalog's file format, selector()
import profiler    # core: the profile's file format, detectors, sizes

COLS_PER_QUERY = 40


def write_catalog(work_dir: str, tables: list[dict], columns: list[dict]) -> None:
    os.makedirs(os.path.join(work_dir, "catalog"), exist_ok=True)
    for name, rows, schema in (("tables", tables, discover.TABLE_SCHEMA), ("columns", columns, discover.COLUMN_SCHEMA)):
        path = os.path.join(work_dir, "catalog", f"{name}.parquet")
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), path + ".tmp")
        os.replace(path + ".tmp", path)


def read_catalog(work_dir: str) -> tuple[list[dict], dict]:
    cat = os.path.join(work_dir, "catalog")
    if not os.path.exists(os.path.join(cat, "tables.parquet")):
        raise FileNotFoundError(f"no catalog in {cat}: run Discover first")
    by = {}
    for c in pq.read_table(os.path.join(cat, "columns.parquet")).to_pylist():
        by.setdefault((c["database"], c["schema"], c["table"]), []).append(c)
    return pq.read_table(os.path.join(cat, "tables.parquet")).to_pylist(), by


def _aggregate(src, d, frm, cols):
    """(rows scanned, {column: {stat: value}}) of some columns, in one query"""
    exprs, keys = ["COUNT(*)"], []

    def add(col, stat, expr):
        if expr is not None:
            exprs.append(expr)
            keys.append((col, stat))

    for c in cols:
        name, dtype = c["column"], c["data_type"]
        e = d.q(name)
        add(name, "non_null", f"COUNT({e})")
        if dtype in profiler.COMPLEX_TYPES:
            continue
        add(name, "distinct", d.distinct(d.left(d.text(e), profiler.TRUNCATE)))
        if dtype != "TEXT":
            continue
        n = d.length(e)
        add(name, "len_min", f"MIN({n})")
        add(name, "len_max", f"MAX({n})")
        add(name, "len_avg", f"AVG(1.0 * {n})")
        add(name, "n_space", d.count_if(f"{e} LIKE {d.lit('% %')}"))
        add(name, "n_rtf", d.count_if(f"{d.left(e, 5)} = {d.lit('{' + chr(92) + 'rtf')}"))
        for det, pattern in profiler.DETECTORS.items():
            rx = d.regex_full(e, pattern)
            add(name, f"n_{det}", d.count_if(rx) if rx else None)
    row = src._rows(f"SELECT {', '.join(exprs)} FROM {frm}")[0]
    stats = {c["column"]: {} for c in cols}
    for (col, stat), v in zip(keys, row[1:]):
        stats[col][stat] = None if v is None else float(v) if stat == "len_avg" else int(v)
    return int(row[0] or 0), stats


def _top(src, d, frm, value, n):
    """[[value, count], ...] of the n most frequent values of an expression"""
    sel = (f"SELECT v, COUNT(*) AS n FROM (SELECT {value} AS v FROM {frm}) t WHERE v IS NOT NULL "
           f"GROUP BY v ORDER BY COUNT(*) DESC")
    return json.dumps([[str(v), int(k)] for v, k in src._rows(d.top(sel, n))])


def profile_table(src, t: dict, cols: list[dict], sample_rows: int) -> list[dict]:
    """one profile row per column, counted inside the database"""
    d = src.dialect
    frm, sampled = d.sample(src._table(t["database"], t["schema"], t["table"]), t.get("rows"), sample_rows)
    out, scanned = [], 0
    for i in range(0, len(cols), COLS_PER_QUERY):
        chunk = cols[i:i + COLS_PER_QUERY]
        try:
            scanned, stats = _aggregate(src, d, frm, chunk)
        except Exception:                                        # noqa: BLE001 one column at a time, so one bad
            stats = {}                                           # column does not lose the others
            for c in chunk:
                try:
                    scanned, s = _aggregate(src, d, frm, [c])
                    stats.update(s)
                except Exception:                                # noqa: BLE001
                    stats[c["column"]] = {"non_null": None}
        for c in chunk:
            s = stats[c["column"]]
            if s.get("non_null") is not None and c["data_type"] not in profiler.COMPLEX_TYPES:
                e = d.q(c["column"])
                try:
                    s["top"] = _top(src, d, frm, d.left(d.text(e), profiler.TRUNCATE), profiler.TOP_N)
                    if c["data_type"] == "TEXT" and d.shape(e):
                        s["shapes"] = _top(src, d, frm, d.shape(e), profiler.SHAPE_N)
                except Exception:                                # noqa: BLE001 the counts stay without them
                    pass
            out.append({"database": t["database"], "schema": t["schema"], "table": t["table"], "column": c["column"],
                        "data_type": c["data_type"], "position": c["position"], "scanned": scanned, "sampled": sampled, **s})
    if out and all(r.get("non_null") is None for r in out):
        raise RuntimeError("no column could be profiled")
    return out


def profile_all(src, work_dir: str, keep, sample_rows: int, restart: bool = False, say=print) -> dict:
    """every catalog table keep() lets through, smallest first; resumes (a table with a file is done)"""
    tables, by = read_catalog(work_dir)
    todo = sorted([t for t in tables if keep(t["schema"], t["table"], t["database"])], key=lambda t: t["rows"] or 0)
    results = {}
    for i, t in enumerate(todo, 1):
        name = f"{t['database']}.{t['schema']}.{t['table']}"
        path = profiler.profile_path(work_dir, t)
        cols = sorted(by.get((t["database"], t["schema"], t["table"]), []), key=lambda c: c["position"])
        start = time.time()
        if os.path.exists(path) and not restart:
            results[name] = "skipped: already done"
            continue
        if t["rows"] == 0 or not cols:
            results[name] = "skipped: empty"
            continue
        try:
            rows = profile_table(src, t, cols, sample_rows)
            before = profiler._profiled_columns(path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            pq.write_table(pa.Table.from_pylist(rows, schema=profiler.PROFILE_SCHEMA), path + ".tmp")
            os.replace(path + ".tmp", path)
            results[name] = "ok"
            if before is not None:                               # columns new or gone: their approvals go
                import review
                now = {r["column"] for r in rows}
                reset = review.forget_approvals(name, (now - before) | (before - now), work_dir)
                if reset:
                    say(f"    {len(reset)} approvals removed, the columns are new in the table or gone from it: {reset[:10]}")
            lost = sum(r.get("non_null") is None for r in rows)
            note = (f"{len(cols)} cols, {rows[0]['scanned']:,} rows" + (" (sample)" if rows[0]["sampled"] else "")
                    + (f", {lost} columns could not be profiled" if lost else ""))
        except Exception as e:                                   # noqa: BLE001 one table must not stop the others
            results[name] = f"failed: {str(e)[:200]}"
            note = results[name]
        say(f"[{i}/{len(todo)}] {name}: {note}  {time.time() - start:.0f}s")
    counts = {}
    for r in results.values():
        counts[r.split(":")[0]] = counts.get(r.split(":")[0], 0) + 1
    say(f"SUMMARY: {counts}")
    return results
