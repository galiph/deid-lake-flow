"""
Rare values and longest values of the columns, counted inside the database, on every kind of source.

The profile keeps the most frequent values of a column (the head). A name or a note hidden in a code column is rare,
and often long: it shows up only in the least frequent values (the tail) or in the longest ones. Profile reads them after
the head, unless config.yaml profile.tail / profile.longest is false; the same way on every database (the SQL pieces come from the source's dialect):

  tail     the n least frequent values of a column: [[value, count], ...]
  longest  the n longest different values of a text column: [[value, count, length], ...]

They are written where the review page reads them (<work_dir>/tail/... and <work_dir>/longest/..., one JSON per table,
{column: [...]}). These files hold values (PHI): they stay in the work dir, like the profiles.

A table sampled by its profile is sampled here too (sample_rows), so the values come from the same kind of read.
Resumes: a column already in its table's file is skipped unless restart. Small tables first.
"""
import json
import os
import time

import profiler
import review

N = 20                      # values kept per column
COLS_PER_QUERY = 20         # columns read in one query (UNION ALL); one at a time when that fails
LONGEST_CHARS = review.LONGEST_CHARS


def _tail_sql(d, frm, col, n):
    v = d.left(d.text(d.q(col)), profiler.TRUNCATE)
    return d.top(f"SELECT v, COUNT(*) AS n FROM (SELECT {v} AS v FROM {frm}) x WHERE v IS NOT NULL "
                 f"GROUP BY v ORDER BY COUNT(*), v", n)


def _longest_sql(d, frm, col, n):
    e = d.text(d.q(col))
    return d.top(f"SELECT v, COUNT(*) AS n, MAX(l) AS l FROM (SELECT {d.left(e, LONGEST_CHARS)} AS v, {d.length(e)} AS l "
                 f"FROM {frm}) x WHERE v IS NOT NULL GROUP BY v ORDER BY MAX(l) DESC, COUNT(*)", n)


KINDS = {"tail": (_tail_sql, review._tail_path), "longest": (_longest_sql, review._longest_path)}


def _row(kind, r):
    v, n = str(r[0]), int(r[1])
    return [v, n] if kind == "tail" else [v, n, int(r[2] or len(v))]


def _read(src, d, kind, frm, cols, n):
    """{column: [values]} of some columns: one query, else one column at a time (a column that fails is left out)"""
    sql_of = KINDS[kind][0]
    width = 3 if kind == "longest" else 2
    parts = [f"SELECT {k} AS k, {', '.join('t%d.%s' % (k, c) for c in ('v', 'n', 'l')[:width])} "
             f"FROM ({sql_of(d, frm, c, n)}) t{k}" for k, c in enumerate(cols)]
    try:
        found = {c: [] for c in cols}
        for r in src._rows("\nUNION ALL\n".join(parts)):
            found[cols[int(r[0])]].append(_row(kind, r[1:]))
        return found, 0
    except Exception:                                            # noqa: BLE001 one column at a time
        found, failed = {}, 0
        for c in cols:
            try:
                found[c] = [_row(kind, r) for r in src._rows(sql_of(d, frm, c, n))]
            except Exception:                                    # noqa: BLE001
                failed += 1
        return found, failed


def wanted(kind, profiles, keep, n=N, only=None):
    """{(db, schema, table): [columns]}: tail = columns with more different values than the head shows; longest = text
    columns with values. only: a set of (db, schema, table, column) to keep to (the review columns)."""
    out = {}
    for key, p in profiles.items():
        db, schema, table, column = key
        if not keep(schema, table, db) or (only is not None and key not in only):
            continue
        if not p.get("non_null") or p.get("data_type") in profiler.COMPLEX_TYPES:
            continue
        if kind == "tail" and 0 < int(p.get("distinct") or 0) <= profiler.TOP_N:
            continue                                             # every value is in the head already
        if kind == "longest" and not (p.get("data_type") == "TEXT" and p.get("len_max")):
            continue
        out.setdefault((db, schema, table), []).append((p.get("position") or 0, column))
    return {k: [c for _, c in sorted(v)] for k, v in out.items()}


def read_all(src, work_dir, kind, keep, n=N, sample_rows=1_000_000, restart=False, only_review=False, say=print):
    """the tail or the longest values of every wanted column of the scope; writes one file per table"""
    from . import profile
    d = src.dialect
    profiles = review._profiles(work_dir)
    if not profiles:
        say(f"{kind}: no profiles: nothing to read")
        return {}
    only = None
    if only_review:
        try:
            only = {(r["database"], r["schema"], r["table"], r["column"]) for r in review.load(work_dir) if r["status"] == "review"}
        except FileNotFoundError:
            raise SystemExit("failed: no review columns yet: run Classify first, or untick 'only the review columns'")
    by_table = wanted(kind, profiles, keep, n, only)
    tables, _ = profile.read_catalog(work_dir)
    rows = {(t["database"], t["schema"], t["table"]): t["rows"] for t in tables}
    order = sorted(by_table, key=lambda k: (rows.get(k) is None, rows.get(k) or 0, k))
    say(f"{kind}: {sum(map(len, by_table.values())):,} columns in {len(order):,} tables; the {n} "
        + ("least frequent values of each" if kind == "tail" else "longest values of each text column"))
    path_of, counts = KINDS[kind][1], {}
    for i, key in enumerate(order, 1):
        db, schema, table = key
        start, t = time.time(), {"database": db, "schema": schema, "table": table}
        path = path_of(work_dir, t)
        done = {}
        if not restart and os.path.exists(path):
            with open(path) as f:
                done = json.load(f)
        todo = [c for c in by_table[key] if c not in done]
        if not todo:
            counts["skipped"] = counts.get("skipped", 0) + 1
            continue
        sampled = any(profiles.get(key + (c,), {}).get("sampled") for c in todo)
        frm = src.read_from(db, schema, table, work_dir)
        if sampled:
            frm = d.sample(frm, rows.get(key), sample_rows)[0]
        failed = 0
        try:
            for j in range(0, len(todo), COLS_PER_QUERY):
                found, bad = _read(src, d, kind, frm, todo[j:j + COLS_PER_QUERY], n)
                failed += bad
                done.update(found)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".tmp", "w") as f:
                    json.dump(done, f)
                os.replace(path + ".tmp", path)
            note = f"{len(todo)} cols" + (" (sample)" if sampled else "") + (f", {failed} columns failed" if failed else "")
            counts["ok"] = counts.get("ok", 0) + 1
        except Exception as e:                                   # noqa: BLE001 one table must not stop the others
            note = f"failed: {str(e)[:200]}"
            counts["failed"] = counts.get("failed", 0) + 1
        say(f"[{kind}] [{i}/{len(order)}] {db}.{schema}.{table}: {note}  {time.time() - start:.0f}s")
    say(f"{kind} done: {counts}")
    return counts
