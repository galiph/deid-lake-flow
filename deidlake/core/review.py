# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Review of the proposed mapping and the final deid map. Run classify() first.

Usage in a notebook:
    from review import summary, shapes, export, build_map

    summary()              # why columns are in review; counts only, no names and no values
    shapes("not dates")    # value shapes of the review columns with this text in the reason
    tails()   # least frequent values of the review columns (for the app); tails(every=True): automatic ones too
    tails_missing()   # how many columns have no tail yet
    longest()   # the 20 longest values of every text column; longest_background(); longest_progress()
    outlier_counts()   # how many rows of each text column are outliers (outlier_rule), counted in Snowflake
    tails_background(); tails_progress()   # the same, without blocking the notebook
    export()               # write decisions.csv: one line per column name to decide
    # ... decide in the browser (app.py), or fill the first cell of each line in an editor ...
    build_map()            # write deid_map.json for every table that is fully decided

decisions.csv holds real values (top_values), so it is PHI and must stay on this machine.
A decision is one of:
    ok      accept the proposal          none    not PHI, leave as is
    drop    remove the column            or an entity name (see ENTITIES)
A line whose column is written as TABLE.COLUMN applies to that table only.
A decision on a column that was classified automatically overrides the automatic proposal.
"""

import csv
import glob
import json
import connection
import os
import re
import time
from collections import Counter, defaultdict

import pyarrow.parquet as pq

from discover import WORK_DIR

ENTITIES = ("id", "timestamp", "date", "masked", "address", "city", "country", "state", "email", "zip",
            "name", "first_name", "middle_name", "last_name", "age", "phone", "organization", "free_text",
            "rule_based_free_text",    # free text cleaned by rules, see below
            "masked_stars", "masked_date", "masked_number")    # the client's own masks: every value becomes ****** / 0001-01-01 / -1 (deid._client_mask)
# rule_based_free_text: free text cleaned by rules, not by the big model; deid treats it like free_text for now
TEXT_ENTITIES = ("free_text", "rule_based_free_text")
OUTLIER_IQR = 3       # too long = longer than Q3 + OUTLIER_IQR x (Q3 - Q1) of the column's lengths (Tukey's far-out fence)
SHAPE_SHARE = 0.05    # letters (or spaces) in fewer than this share of the values: a value with them is an outlier
DECISION_FIELDS = ["decision", "column", "tables", "type", "distinct", "proposed", "reason",
                   "comment", "shapes", "top_values", "by"]    # by: "model" = decided by suggest.auto_decide


def load(work_dir=WORK_DIR):
    with open(os.path.join(work_dir, "mapping", "mapping_review.csv"), newline="") as f:
        rows = list(csv.DictReader(f))
    return _with_recounts(rows, work_dir)


_POLICY = {}    # (path, mtime) -> the client policy, read once


def client_policy_lines(work_dir=WORK_DIR):
    """
    The columns the client masks on purpose: <work_dir>/client_policy.xlsx (or .csv), one line per column with
    DATABASE_NAME, TABLE_NAME, COLUMN_NAME and POLICY_STATUS (other columns are ignored; no schema in it).
    Returns ([(DATABASE, TABLE, COLUMN, STATUS)], problem or "", file name).  (Real names: the file stays on this machine.)
    """
    paths = sorted(glob.glob(os.path.join(work_dir, "client_policy*.xlsx")) + glob.glob(os.path.join(work_dir, "client_policy*.csv")))
    if not paths:
        return [], "", ""
    path = paths[-1]
    name = os.path.basename(path)
    key = (path, os.path.getmtime(path))
    if key in _POLICY:
        return _POLICY[key]
    try:
        if path.endswith(".csv"):
            with open(path, newline="", encoding="utf-8-sig") as f:
                lines = [list(row) for row in csv.reader(f)]
        else:
            import openpyxl
            sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
            lines = [["" if v is None else str(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    except ImportError:
        return [], f"{name}: openpyxl is not installed; save the sheet as client_policy.csv", name
    except Exception as e:
        return [], f"{name}: {str(e)[:200]}", name
    head = next((i for i, row in enumerate(lines[:20]) if {"TABLE_NAME", "COLUMN_NAME"} <= {c.strip().upper() for c in row}), None)
    if head is None:
        return [], f"{name}: no TABLE_NAME, COLUMN_NAME header in the first 20 lines", name
    cols = [c.strip().upper() for c in lines[head]]
    at = {n: cols.index(n) for n in ("DATABASE_NAME", "TABLE_NAME", "COLUMN_NAME", "POLICY_STATUS") if n in cols}
    out = []
    for row in lines[head + 1:]:
        cell = lambda n: (row[at[n]] if n in at and at[n] < len(row) else "").strip().upper()
        if cell("TABLE_NAME") and cell("COLUMN_NAME"):
            out.append((cell("DATABASE_NAME"), cell("TABLE_NAME"), cell("COLUMN_NAME"), cell("POLICY_STATUS") or "LISTED"))
    _POLICY.clear()
    _POLICY[key] = (out, "", name)
    return _POLICY[key]


def read_client_policy(work_dir=WORK_DIR):
    """
    The client policy by (TABLE, COLUMN): the database names of the client's list differ from ours, so the
    match is on the table name and the column name. Returns ({(TABLE, COLUMN): status}, problem or "").
    Two lines of one table and column in different databases with different statuses: "A / B".
    """
    lines, problem, _ = client_policy_lines(work_dir)
    out = defaultdict(set)
    for _db, table, column, status in lines:
        out[table, column].add(status)
    return {k: " / ".join(sorted(v)) for k, v in out.items()}, problem


def client_policy_of(policy, r):
    """The client's policy status of one table's column ("" = not in the client's list), by table and column name."""
    return policy.get((r["table"].upper(), r["column"].upper()), "")


def client_policy_report(work_dir=WORK_DIR, show=40):
    """
    Which tables and columns of the client's masked list are in our tables, by table name (the database
    names differ). Prints names only (no values) and writes the whole match to
    <work_dir>/stats/client_policy_match_<time>.csv (this machine only).
    """
    lines, problem, name = client_policy_lines(work_dir)
    if problem or not lines:
        print(problem or f"no client_policy.xlsx or client_policy.csv in {work_dir}")
        return
    rows = load(work_dir)
    sources, approved = _sources(work_dir), read_approved(work_dir)
    ours = defaultdict(lambda: defaultdict(list))    # TABLE -> COLUMN -> [our rows]
    for r in rows:
        ours[r["table"].upper()][r["column"].upper()].append(r)
    where = {t: sorted({f"{r['database']}.{r['schema']}" for rs in cs.values() for r in rs}) for t, cs in ours.items()}

    theirs = defaultdict(lambda: defaultdict(set))    # TABLE -> COLUMN -> {statuses}
    dbs = defaultdict(set)
    for db, table, column, status in lines:
        theirs[table][column].add(status)
        dbs[table].add(db or "-")
    found = [t for t in theirs if t in ours]
    missing = sorted(t for t in theirs if t not in ours)
    n_cols = sum(len(c) for c in theirs.values())
    print(f"{name}: {len(lines)} lines, {len({d for s in dbs.values() for d in s})} databases, {len(theirs)} tables, {n_cols} table columns")
    print(f"statuses: " + ", ".join(f"{s} {n}" for s, n in Counter(l[3] for l in lines).most_common()))
    print(f"our review file: {len(ours)} table names, {len(rows)} table columns\n")
    print(f"TABLES   in our tables: {len(found)} of {len(theirs)}   not in ours: {len(missing)}")

    out, col_hit, col_miss = [], 0, 0
    show_now = lambda e: "-" if e is None else e or "none"
    width = max([5] + [len(t) for t in theirs])
    if found:
        print(f"\n{'table':<{width}}  {'their cols':>10} {'in ours':>7} {'missing':>7}  our db.schema   | their db")
    for t in sorted(found):
        cols = theirs[t]
        hit = [c for c in cols if c in ours[t]]
        col_hit += len(hit)
        col_miss += len(cols) - len(hit)
        print(f"{t:<{width}}  {len(cols):>10} {len(hit):>7} {len(cols) - len(hit):>7}  {', '.join(where[t])}   | {', '.join(sorted(dbs[t]))}")
        for c in sorted(cols):
            for r in ours[t].get(c) or [None]:
                now = _now(r, sources, approved)[0] if r else None
                out.append({"their_db": ", ".join(sorted(dbs[t])), "table": t, "column": c, "status": " / ".join(sorted(cols[c])),
                            "in_ours": "yes" if r else "no", "our_db": r["database"] if r else "", "our_schema": r["schema"] if r else "",
                            "our_now": show_now(now) if r else ""})
    for t in missing:
        for c in sorted(theirs[t]):
            out.append({"their_db": ", ".join(sorted(dbs[t])), "table": t, "column": c, "status": " / ".join(sorted(theirs[t][c])),
                        "in_ours": "no table", "our_db": "", "our_schema": "", "our_now": ""})
    if found:
        print(f"\nCOLUMNS  of the matched tables: {col_hit} in ours, {col_miss} not in ours")
    # the columns the client masks that we leave as they are (not PHI or undecided)
    open_ = [o for o in out if o["in_ours"] == "yes" and o["our_now"] in ("none", "-")]
    if open_:
        print(f"\nmasked by the client, but not PHI or undecided here: {len(open_)} (first {min(show, len(open_))})")
        for o in open_[:show]:
            print(f"  {o['our_schema']}.{o['table']}.{o['column']:<30} now {o['our_now']:<6} client {o['status']}")
    if missing:
        print(f"\ntheir tables not in ours (first {min(show, len(missing))}):")
        for t in missing[:show]:
            near = sorted(o for o in ours if t in o or o in t)[:3]
            print(f"  {t}" + (f"   similar here: {', '.join(near)}" if near else ""))
    # columns of their list found in our tables under another table name
    elsewhere = Counter()
    for t in missing:
        for c in theirs[t]:
            if any(c in cs for cs in ours.values()):
                elsewhere[t] += 1
    if elsewhere:
        print(f"\ntheir tables not in ours whose column names are in our tables: {len(elsewhere)} (columns: {sum(elsewhere.values())})")

    folder = os.path.join(work_dir, "stats")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"client_policy_match_{time.strftime('%Y%m%d_%H%M%S')}.csv")
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]) if out else ["table"])
        w.writeheader()
        w.writerows(out)
    print(f"\nall lines: {path}")


def _recount_path(work_dir, r):
    safe = lambda name: re.sub(r"[^A-Za-z0-9_.$-]", "_", name)
    return os.path.join(work_dir, "recount", safe(r["database"]), safe(r["schema"]), safe(r["table"]) + ".json")


def _read_recount(work_dir, r):
    path = _recount_path(work_dir, r)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def _with_recounts(rows, work_dir):
    """Columns recounted on the whole table (recount()) get the whole-table numbers in place of the sampled ones:
    distinct, null % and evidence ("no values" becomes "values seen" when the whole table has some)."""
    if not os.path.isdir(os.path.join(work_dir, "recount")):
        return rows
    files = {}
    for r in rows:
        path = _recount_path(work_dir, r)
        if path not in files:
            files[path] = _read_recount(work_dir, r)
        s = files[path].get(r["column"])
        if not s or s.get("non_null") is None:
            continue
        r["distinct"] = str(s.get("distinct") or 0)
        if s.get("rows"):
            r["null_pct"] = str(round(100 * (1 - s["non_null"] / s["rows"]), 4))
        if s["non_null"] and r.get("evidence") == "empty":
            r["evidence"] = "values"
        r["recounted"] = "1"
    return rows


def _kind(r):
    """The reason without its numbers, so equal reasons group together."""
    return re.sub(r"\d[\d,]*%?", "N", r["reason"].split("; other tables")[0])


_GUARD = re.compile(r"PHI Guard: PHI in (\d+) of (\d+) rare values, (\d+) of all (\d+) seen")    # written by classify._guard


def guard_of(r):
    """What PHI Guard said of the column in one table: [rare values with PHI, rare values, values with PHI, values seen],
    or None when it was not asked."""
    m = _GUARD.search(r["reason"] or "")
    return [int(x) for x in m.groups()] if m else None


def _shown_reason(rs):
    """The first table's reason with its real numbers; when there are more tables, say which one it is."""
    reason = rs[0]["reason"].split("; other tables")[0]
    return reason if len(rs) == 1 else f"{reason} (in 1 of {len(rs)} tables)"


def _profiles(work_dir):
    out = {}
    for path in glob.glob(os.path.join(work_dir, "profile", "*", "*", "*.parquet")):
        for p in pq.read_table(path).to_pylist():
            out[p["database"], p["schema"], p["table"], p["column"]] = p
    for path in glob.glob(os.path.join(work_dir, "recount", "*", "*", "*.json")):    # whole-table stats in place of the sample
        with open(path) as f:
            for column, s in json.load(f).items():
                key = s.get("key")
                if key and s.get("non_null") is not None and tuple(key) + (column,) in out:
                    out[tuple(key) + (column,)].update({k: v for k, v in s.items() if k not in ("key", "rows")}, recounted=True)
    return out


def _key(r):
    return r["database"], r["schema"], r["table"], r["column"]


def _counts(profiles, rows, stat, width=40):
    """Add up the [value, count] lists ("top" or "shapes") of some columns."""
    total = Counter()
    for r in rows:
        for value, n in json.loads(profiles.get(_key(r), {}).get(stat) or "[]"):
            if value is not None:
                total[str(value)[:width]] += n
    return total


def _tail_path(work_dir, r):
    safe = lambda name: re.sub(r"[^A-Za-z0-9_.$-]", "_", name)
    return os.path.join(work_dir, "tail", safe(r["database"]), safe(r["schema"]), safe(r["table"]) + ".json")


def _read_tail(work_dir, r):
    path = _tail_path(work_dir, r)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def _cut(value):
    """A value as the profile and the tail keep it (cut to profiler.TRUNCATE characters): the longest values are
    kept longer, so one long value would else count as two different ones."""
    from profiler import TRUNCATE
    return str(value)[:TRUNCATE]


def _seen_count(tail, longest):
    """How many different values the tail and the longest values hold (read apart from the profile). A profile
    of a sample can count fewer distinct values than these show: then this is the better floor."""
    return len({_cut(v[0]) for v in tail or []} | {_cut(v[0]) for v in longest or []})


def stale_reasons(p, tail, longest, n_rows):
    """Why the profile p of a column does not fit its tail and longest values (read later, from the table as
    it was then) or the row count of the catalog: the table changed between these reads (a staging table that
    is loaded again, for one). [] = it fits. Counts only, no values."""
    head = [x for x in json.loads(p.get("top") or "[]") if x[0] is not None]
    distinct, seen = int(p.get("distinct") or 0), _seen_count(tail, longest)
    out = []
    if seen > distinct:
        out.append(f"longest and tail hold {seen:,} different values, the profile counted {distinct:,}")
    if p.get("sampled"):
        return out
    known = {_cut(x[0]) for x in head}
    other = {_cut(x[0]): x[1] for x in (tail or []) + (longest or []) if _cut(x[0]) not in known}    # a value in both counts once
    covered = sum(x[1] for x in head) + sum(other.values())
    if n_rows is not None and covered > max(n_rows, p.get("scanned") or 0):
        out.append(f"head, longest and tail together cover {covered:,} rows, the table had {n_rows:,}")
    return out


def _wants_tail(r, every, n):
    """Does this column need a tail? Review columns always; automatic ones only with every=True,
    and not when all its values fit in the tail (distinct <= n): the head shows them already."""
    if r["status"] == "review":
        return True
    distinct = int(r["distinct"] or 0)
    return every and not (0 < distinct <= n)


def tails_missing(work_dir=WORK_DIR, n=20, say=print):
    """How many columns have no tail yet, review and automatic, per schema. Counts only, no values."""
    count = defaultdict(Counter)
    for r in load(work_dir):
        if r["column"] not in _read_tail(work_dir, r):
            kind = "review" if r["status"] == "review" else "automatic" if _wants_tail(r, True, n) else "automatic, few values"
            count[f'{r["database"]}.{r["schema"]}'][kind] += 1
    kinds = ("review", "automatic", "automatic, few values")
    total = Counter()
    for c in count.values():
        total.update(c)
    say(f"columns without a tail: " + ", ".join(f"{k} {total[k]:,}" for k in kinds))
    say(f"  {'schema':<40} " + " ".join(f"{k:>22}" for k in kinds))
    for schema, c in sorted(count.items()):
        say(f"  {schema:<40} " + " ".join(f"{c[k]:>22,}" for k in kinds))
    say("review.tails(every=True) computes the review and automatic ones; \"few values\" are skipped: the head holds all their values")
    return total


@connection.old_call
def tails(work_dir=WORK_DIR, n=20, cols_per_query=20, restart=False, every=False, tables=None, say=print):
    """
    Least frequent values (the "tail") of every review column, computed inside Snowflake.
    every=True: the automatic columns too (except those with at most n distinct values).
    The profile only keeps the most frequent values; rare values are where names and
    free text show up. Tables that were sampled for the profile are sampled here too.
    Resumes: columns that already have a tail are skipped. Small tables go first, views last.
    tables: only these {(db, schema, table)} (with restart=True: their tails anew, e.g. after a new profile).
    Output: <work_dir>/tail/<DB>/<SCHEMA>/<TABLE>.json = {column: [[value, count], ...]}  (PHI)
    """
    import snowflake.connector
    from profiler import TRUNCATE, _q, sample_clause, table_sql, unhex

    profiles, by_table = _profiles(work_dir), defaultdict(list)
    n_rows = {(t["database"], t["schema"], t["table"]): t["rows"]
              for t in pq.read_table(os.path.join(work_dir, "catalog", "tables.parquet")).to_pylist()}
    for r in load(work_dir):
        if _wants_tail(r, every, n):
            by_table[r["database"], r["schema"], r["table"]].append(r)
    if tables is not None:
        by_table = {k: v for k, v in by_table.items() if k in tables}
    say(f"{sum(map(len, by_table.values())):,} columns in {len(by_table):,} tables" + (" (review and automatic)" if every else " (review)"))

    with connection.connect() as conn, conn.cursor() as cur:
        # small tables first; views have no row count and can be slow, so they go last
        order = sorted(by_table.items(), key=lambda kv: (n_rows.get(kv[0]) is None, n_rows.get(kv[0]) or 0, kv[0]))
        for i, ((db, schema, table), rs) in enumerate(order, 1):
            start = time.time()
            done = {} if restart else _read_tail(work_dir, rs[0])
            todo = [r["column"] for r in rs if r["column"] not in done]
            if todo:
                say(f"[{i}/{len(by_table)}] {db}.{schema}.{table}: started, {len(todo)} columns, {n_rows.get((db, schema, table)) or '?'} rows")
            sampled = profiles.get(_key(rs[0]), {}).get("sampled")
            source = table_sql(db, schema, table, work_dir) + (sample_clause(n_rows.get((db, schema, table))) if sampled else "")
            try:
                for j in range(0, len(todo), cols_per_query):
                    chunk = todo[j:j + cols_per_query]
                    sql = "\nUNION ALL\n".join(
                        f"SELECT {k} AS k, v, n FROM (SELECT HEX_ENCODE(LEFT({_q(c)}::VARCHAR, {TRUNCATE})) AS v, COUNT(*) AS n "
                        f"FROM {source} WHERE {_q(c)} IS NOT NULL GROUP BY 1 ORDER BY n, v LIMIT {n})"
                        for k, c in enumerate(chunk))
                    found = {c: [] for c in chunk}
                    for k, value, count in cur.execute(sql).fetchall():
                        found[chunk[int(k)]].append([unhex(value), int(count)])
                    done.update(found)
                    path = _tail_path(work_dir, rs[0])
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path + ".tmp", "w") as f:
                        json.dump(done, f)
                    os.replace(path + ".tmp", path)
                note = f"{len(todo)} columns" if todo else "already done"
            except Exception as e:
                note = f"failed: {str(e)[:200]}"
            say(f"[{i}/{len(by_table)}] {db}.{schema}.{table}: {note}  {time.time() - start:.0f}s")
    say("DONE")


def _wants_recount(r, profiles):
    """The sampled profile saw no value (distinct 0) or failed: count it again on the whole table."""
    p = profiles.get(_key(r), {})
    return not int(r["distinct"] or 0) and (p.get("sampled") or p.get("non_null") is None)


@connection.old_call
def recount(work_dir=WORK_DIR, cols_per_query=20, restart=False, say=print):
    """
    The profile statistics again, on the whole table (no sample), for the columns whose sampled
    profile saw no value: mostly null columns whose few values the sample missed. Same query as the
    profile (count, distinct, most frequent values, lengths...).
    Afterwards the review app, the tail and the rules use these numbers. Resumes; small tables first, views last.
    Output: <work_dir>/recount/<DB>/<SCHEMA>/<TABLE>.json = {column: {stat: value, "rows": n, "key": [db, schema, table]}}  (PHI: top values)
    """
    from profiler import TOP_N, _query

    profiles, by_table = _profiles(work_dir), defaultdict(list)
    n_rows = {(t["database"], t["schema"], t["table"]): t["rows"]
              for t in pq.read_table(os.path.join(work_dir, "catalog", "tables.parquet")).to_pylist()}
    with open(os.path.join(work_dir, "mapping", "mapping_review.csv"), newline="") as f:    # the sampled numbers, not the recounts
        for r in csv.DictReader(f):
            if _wants_recount(r, profiles):
                by_table[r["database"], r["schema"], r["table"]].append(r)
    say(f"{sum(map(len, by_table.values())):,} columns in {len(by_table):,} tables saw no value in the sample")

    with connection.connect() as conn, conn.cursor() as cur:
        order = sorted(by_table.items(), key=lambda kv: (n_rows.get(kv[0]) is None, n_rows.get(kv[0]) or 0, kv[0]))
        for i, ((db, schema, table), rs) in enumerate(order, 1):
            start = time.time()
            done = {} if restart else _read_recount(work_dir, rs[0])
            todo = [r for r in rs if r["column"] not in done]
            errors, found = [], 0
            if todo:
                say(f"[{i}/{len(by_table)}] {db}.{schema}.{table}: started, {len(todo)} columns, {n_rows.get((db, schema, table)) or '?'} rows")
            t = {"database": db, "schema": schema, "table": table}
            for j in range(0, len(todo), cols_per_query):
                chunk = [{"column": r["column"], "data_type": r["data_type"]} for r in todo[j:j + cols_per_query]]
                scanned, stats = _query(cur, t, chunk, "", TOP_N, errors)
                for c in chunk:
                    s = stats.get(c["column"], {})
                    if s.pop("failed", False):
                        continue
                    done[c["column"]] = dict(s, rows=scanned, key=[db, schema, table])
                    found += bool(s.get("non_null"))
                path = _recount_path(work_dir, rs[0])
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".tmp", "w") as f:
                    json.dump(done, f)
                os.replace(path + ".tmp", path)
            note = (f"{len(todo)} columns, {found} with values" + (f", {len(errors)} failed" if errors else "")) if todo else "already done"
            say(f"[{i}/{len(by_table)}] {db}.{schema}.{table}: {note}  {time.time() - start:.0f}s")
    say("DONE: now run Classify (the rules see the whole-table numbers), then Rare values for the columns that got values")


@connection.old_call
def recount_background(**options):
    """Run recount() in the background; progress in <work_dir>/recount.log (names and timings, no values)."""
    from profiler import spawn
    return spawn(recount, os.path.join(options.get("work_dir", WORK_DIR), "recount.log"), **options)


@connection.old_call
def tails_background(**options):
    """
    Run tails() in the background, so the notebook stays free. Takes the same options.
    Progress goes to <work_dir>/tails.log (table names and timings, no values); read it with
    tails_progress(). It stops when the kernel restarts; run it again and it resumes.
    """
    from profiler import spawn
    return spawn(tails, os.path.join(options.get("work_dir", WORK_DIR), "tails.log"), **options)


def tails_progress(work_dir=WORK_DIR, n=15):
    from profiler import tail
    tail(os.path.join(work_dir, "tails.log"), n)


def _outliers_path(work_dir, r):
    return _tail_path(work_dir, r).replace(os.sep + "tail" + os.sep, os.sep + "outliers" + os.sep, 1)


def read_outlier_counts(work_dir, r):
    """{column: counts} of one table; lines counted under an older rule (no "k") are left out: count again."""
    path = _outliers_path(work_dir, r)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {c: d for c, d in json.load(f).items() if isinstance(d, dict) and "k" in d}


@connection.old_call
def outlier_counts(work_dir=WORK_DIR, cols_per_query=40, restart=False, k=OUTLIER_IQR, say=print):
    """
    How many rows of each text column are outliers (see outlier_rule), counted inside Snowflake:
    the tail only shows 20 values, this counts all of them. Two queries per table: the lengths
    (percentiles 25, 50, 75, 95, 99, 99.9 and the longest), then the counts with cut = Q3 + k x (Q3 - Q1):
    the middle half of the lengths sets what is usual, so a column of drug names (lengths 20-35) gets a
    high cut and a column of ids (always 8) a cut of 8.
    Only numbers come out, no values. Tables that were sampled for the profile are sampled here too
    (then the numbers are of the sample). Resumes: columns that are done are skipped.
    distinct = how many different outlier values (approximate).
    Output: <work_dir>/outliers/<DB>/<SCHEMA>/<TABLE>.json = {column: {"rows", "outliers", "distinct",
    "long", "letters", "spaces", "cut", "k", "lengths": {"p25", "p50", "p75", "p95", "p99", "p999", "max"}, "sampled"}};
    "letters" / "spaces" are null where that test is off.
    """
    import math
    import snowflake.connector
    from profiler import _q, sample_clause, table_sql

    profiles, by_table = _profiles(work_dir), defaultdict(list)
    n_rows = {(t["database"], t["schema"], t["table"]): t["rows"]
              for t in pq.read_table(os.path.join(work_dir, "catalog", "tables.parquet")).to_pylist()}
    for r in load(work_dir):
        p = profiles.get(_key(r), {})
        rule = outlier_rule(p) if p.get("data_type") == "TEXT" else None
        same = by_table[r["database"], r["schema"], r["table"]]
        if rule and all(r["column"] != o["column"] for o, _ in same):    # a column listed twice is counted once
            same.append((r, rule))
    by_table = {k: v for k, v in by_table.items() if v}
    say(f"{sum(map(len, by_table.values())):,} text columns to check in {len(by_table):,} tables; "
        f"too long = longer than Q3 + {k:g} x (Q3 - Q1) of the lengths")
    marks = (("p25", 0.25), ("p50", 0.5), ("p75", 0.75), ("p95", 0.95), ("p99", 0.99), ("p999", 0.999))

    with connection.connect() as conn, conn.cursor() as cur:
        order = sorted(by_table.items(), key=lambda kv: (n_rows.get(kv[0]) is None, n_rows.get(kv[0]) or 0, kv[0]))
        for i, ((db, schema, table), rs) in enumerate(order, 1):
            start = time.time()
            done = {} if restart else read_outlier_counts(work_dir, rs[0][0])
            todo = [(r, rule) for r, rule in rs if done.get(r["column"], {}).get("k") != k]    # not yet, or with another rule
            if not todo:
                continue
            sampled = bool(profiles.get(_key(rs[0][0]), {}).get("sampled"))
            source = table_sql(db, schema, table, work_dir) + (sample_clause(n_rows.get((db, schema, table))) if sampled else "")
            try:
                for j in range(0, len(todo), cols_per_query):
                    chunk = todo[j:j + cols_per_query]
                    # 1. the lengths
                    exprs = []
                    for r, _ in chunk:
                        c = _q(r["column"])
                        exprs += [f"APPROX_PERCENTILE(LEN({c}), {q})" for _, q in marks] + [f"MAX(LEN({c}))"]
                    got, lengths = cur.execute(f"SELECT {', '.join(exprs)} FROM {source}").fetchone(), {}
                    for n, (r, _) in enumerate(chunk):
                        vals = got[n * (len(marks) + 1):(n + 1) * (len(marks) + 1)]
                        ln = dict(zip((m for m, _ in marks), (None if v is None else round(float(v), 1) for v in vals[:-1])), max=vals[-1])
                        q1, q3 = ln["p25"], ln["p75"]
                        ln["cut"] = None if q1 is None or q3 is None else q3 + k * (q3 - q1)
                        lengths[r["column"]] = ln
                    # 2. the counts, with the cut of each column
                    exprs, shapes = [], []
                    for r, rule in chunk:
                        c, cut = _q(r["column"]), lengths[r["column"]]["cut"]
                        cut = math.ceil(cut) if cut is not None else None
                        tests = [f"LEN({c}) > {cut}" if cut is not None else "FALSE"]
                        tests += [f"REGEXP_LIKE({c}, $$.*[[:alpha:]].*$$, 's')"] if rule["letters"] else []
                        tests += [f"REGEXP_LIKE(TRIM({c}), $$.*\\s.*$$, 's')"] if rule["spaces"] else []
                        odd = " OR ".join(tests)
                        exprs += [f"COUNT({c})", f"COUNT_IF({odd})", f"APPROX_COUNT_DISTINCT(IFF({odd}, {c}, NULL))"] + [f"COUNT_IF({t})" for t in tests]
                        shapes.append((r, rule, cut, len(tests)))
                    got, pos = cur.execute(f"SELECT {', '.join(exprs)} FROM {source}").fetchone(), 0
                    for r, rule, cut, n_tests in shapes:
                        vals, pos = list(got[pos:pos + 3 + n_tests]), pos + 3 + n_tests
                        rest = vals[4:]
                        ln = lengths[r["column"]]
                        done[r["column"]] = {"rows": vals[0], "outliers": vals[1], "distinct": vals[2], "long": vals[3],
                                             "letters": rest.pop(0) if rule["letters"] else None,
                                             "spaces": rest.pop(0) if rule["spaces"] else None,
                                             "cut": cut, "k": k, "sampled": sampled,
                                             "lengths": {m: ln[m] for m in ("p25", "p50", "p75", "p95", "p99", "p999", "max")}}
                    path = _outliers_path(work_dir, rs[0][0])
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path + ".tmp", "w") as f:
                        json.dump(done, f)
                    os.replace(path + ".tmp", path)
                note = f"{len(todo)} columns"
            except Exception as e:
                note = f"failed: {str(e)[:200]}"
            say(f"[{i}/{len(by_table)}] {db}.{schema}.{table}: {note}  {time.time() - start:.0f}s")
    say("DONE")


@connection.old_call
def outlier_counts_background(**options):
    """outlier_counts() in the background; progress in <work_dir>/outliers.log (tables and timings, no values)."""
    from profiler import spawn
    return spawn(outlier_counts, os.path.join(options.get("work_dir", WORK_DIR), "outliers.log"), **options)


LONGEST_CHARS = 1000    # longest values are kept up to this many characters (their full length is kept too)


def _longest_path(work_dir, r):
    return _tail_path(work_dir, r).replace(os.sep + "tail" + os.sep, os.sep + "longest" + os.sep, 1)


def read_longest(work_dir, r):
    path = _longest_path(work_dir, r)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def _wants_longest(p, entity=None):
    """Every text column with values, free text included."""
    return p.get("data_type") == "TEXT" and bool(p.get("len_max"))


@connection.old_call
def longest(work_dir=WORK_DIR, n=20, cols_per_query=20, restart=False, tables=None, say=print):
    """
    The n longest different values of every text column, from Snowflake: head and tail show the
    frequent and the rare values; a name or a note hidden in a column of short values is long and
    shows up here. Every text column, free text included. Sampled tables are sampled here too.
    Resumes: columns that are done are skipped (after a stop, run it again). Small tables first, views last.
    tables: only these {(db, schema, table)} (with restart=True: their longest values anew).
    Progress: one line per table, "[i/N] table: k columns  seconds"; longest_background() writes it to
    <work_dir>/longest.log, read it with longest_progress().
    Output: <work_dir>/longest/<DB>/<SCHEMA>/<TABLE>.json = {column: [[value, count, length], ...]}  (PHI)
    """
    import snowflake.connector
    from profiler import _q, sample_clause, table_sql, unhex

    profiles, by_table = _profiles(work_dir), defaultdict(list)
    sources, approved = _sources(work_dir), read_approved(work_dir)
    n_rows = {(t["database"], t["schema"], t["table"]): t["rows"]
              for t in pq.read_table(os.path.join(work_dir, "catalog", "tables.parquet")).to_pylist()}
    for r in load(work_dir):
        same = by_table[r["database"], r["schema"], r["table"]]
        if _wants_longest(profiles.get(_key(r), {}), _now(r, sources, approved)[0]) and r["column"] not in same:
            same.append(r["column"])
    by_table = {k: v for k, v in by_table.items() if v and (tables is None or k in tables)}
    left = sum(len([c for c in cols if c not in read_longest(work_dir, {"database": k[0], "schema": k[1], "table": k[2]})])
               for k, cols in by_table.items())
    say(f"{sum(map(len, by_table.values())):,} text columns in {len(by_table):,} tables, {left:,} of them still to do; "
        f"the {n} longest values of each")

    with connection.connect() as conn, conn.cursor() as cur:
        order = sorted(by_table.items(), key=lambda kv: (n_rows.get(kv[0]) is None, n_rows.get(kv[0]) or 0, kv[0]))
        for i, ((db, schema, table), cols) in enumerate(order, 1):
            start, first = time.time(), {"database": db, "schema": schema, "table": table}
            done = {} if restart else read_longest(work_dir, first)
            todo = [c for c in cols if c not in done]
            if not todo:
                continue
            sampled = bool(profiles.get((db, schema, table, cols[0]), {}).get("sampled"))
            source = table_sql(db, schema, table, work_dir) + (sample_clause(n_rows.get((db, schema, table))) if sampled else "")
            try:
                for j in range(0, len(todo), cols_per_query):
                    chunk = todo[j:j + cols_per_query]
                    sql = "\nUNION ALL\n".join(
                        f"SELECT {k} AS k, v, n, l FROM (SELECT HEX_ENCODE(LEFT({_q(c)}::VARCHAR, {LONGEST_CHARS})) AS v, COUNT(*) AS n, "
                        f"MAX(LEN({_q(c)})) AS l FROM {source} WHERE {_q(c)} IS NOT NULL GROUP BY 1 ORDER BY l DESC, n LIMIT {n})"
                        for k, c in enumerate(chunk))
                    found = {c: [] for c in chunk}
                    for k, value, count, length in cur.execute(sql).fetchall():
                        found[chunk[int(k)]].append([unhex(value), int(count), int(length)])
                    done.update(found)
                    path = _longest_path(work_dir, first)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path + ".tmp", "w") as f:
                        json.dump(done, f)
                    os.replace(path + ".tmp", path)
                note = f"{len(todo)} columns"
            except Exception as e:
                note = f"failed: {str(e)[:200]}"
            say(f"[{i}/{len(by_table)}] {db}.{schema}.{table}: {note}  {time.time() - start:.0f}s")
    say("DONE")


@connection.old_call
def longest_background(**options):
    """longest() in the background; progress in <work_dir>/longest.log (tables and timings, no values)."""
    from profiler import spawn
    return spawn(longest, os.path.join(options.get("work_dir", WORK_DIR), "longest.log"), **options)


def longest_progress(work_dir=WORK_DIR, n=15):
    from profiler import tail
    tail(os.path.join(work_dir, "longest.log"), n)


UNIQUE_MAX = 1_000_000    # unique values exported per table at most (most frequent first)


@connection.old_call
def export_unique(column, tables, work_dir=WORK_DIR, limit=UNIQUE_MAX, say=print):
    """
    Every different value of one column in some tables, with how often it occurs, straight from
    Snowflake (the whole table, not a sample; values are not cut). Most frequent first; null is one line.
      tables : ["DB.SCHEMA.TABLE", ...]
    Writes <work_dir>/exports/unique_<COLUMN>_<scope>_<time>.csv: table, value, count, is_null ("yes" on the
    null line, whose value is empty; an empty text has an empty value and no "yes").  (PHI: stays on this machine)
    Returns (path, lines, tables cut at limit).
    """
    import csv
    import snowflake.connector
    from profiler import _q, table_sql, unhex

    known = {_table_key(r) for r in load(work_dir) if r["column"] == column}
    tables = [t for t in tables if t in known]
    if not tables:
        raise ValueError(f"{column} is in none of these tables")
    scope = tables[0].split(".")[-1] if len(tables) == 1 else f"{len(tables)}_tables"
    safe = lambda s: re.sub(r"[^A-Za-z0-9_.-]", "_", s)
    folder = os.path.join(work_dir, "exports")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"unique_{safe(column)}_{safe(scope)}_{time.strftime('%Y%m%d_%H%M%S')}.csv")
    lines, cut = 0, []
    with connection.connect() as conn, conn.cursor() as cur, open(path + ".tmp", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL)
        w.writerow(["table", "value", "count", "is_null"])
        for t in sorted(tables):
            db, schema, table = t.split(".", 2)
            c = _q(column)
            sql = (f"SELECT HEX_ENCODE({c}::VARCHAR) AS v, COUNT(*) AS n FROM {table_sql(db, schema, table, work_dir)} "
                   f"GROUP BY 1 ORDER BY n DESC, v LIMIT {limit + 1}")
            got = cur.execute(sql).fetchall()
            if len(got) > limit:
                cut.append(t)
                got = got[:limit]
            for v, n in got:
                w.writerow([t, "" if v is None else unhex(v), int(n), "yes" if v is None else ""])
            lines += len(got)
            say(f"{t}: {len(got):,} different values" + (f" (cut at {limit:,})" if t in cut else ""))
    os.replace(path + ".tmp", path)
    return path, lines, cut


def catalog(work_dir=WORK_DIR, profiles=None):
    """
    What the review app lists: every table, and one item per column name (review and
    automatic) with its proposal, the reason and the decision so far. No data values.
    """
    decisions = {d["column"]: d for d in _read_decisions(work_dir)}
    suggestions, gold = read_suggestions(work_dir), read_gold(work_dir)
    covered = lambda r: gold_entity(r, gold) is not None
    approved = read_approved(work_dir)
    frozen = lambda r: approved.get(_table_key(r), {}).get(r["column"])
    sources = _sources(work_dir)
    profiles = _profiles(work_dir) if profiles is None else profiles
    tails = {}    # one read per tail file
    tail_of = lambda r: (tails[_tail_path(work_dir, r)] if _tail_path(work_dir, r) in tails
                         else tails.setdefault(_tail_path(work_dir, r), _read_tail(work_dir, r))).get(r["column"])

    counts = {}
    count_of = lambda r: (counts[_outliers_path(work_dir, r)] if _outliers_path(work_dir, r) in counts
                          else counts.setdefault(_outliers_path(work_dir, r), read_outlier_counts(work_dir, r))).get(r["column"])

    cat_path = os.path.join(work_dir, "catalog", "tables.parquet")
    n_rows = {(t["database"], t["schema"], t["table"]): t["rows"] for t in pq.read_table(
        cat_path, columns=["database", "schema", "table", "rows"]).to_pylist()} if os.path.exists(cat_path) else {}
    longs = {}    # one read per longest file
    long_of = lambda r: (longs[_longest_path(work_dir, r)] if _longest_path(work_dir, r) in longs
                         else longs.setdefault(_longest_path(work_dir, r), read_longest(work_dir, r))).get(r["column"])

    def missed(r):
        """The profile counted fewer distinct values than the tail and the longest values hold (the profile read a
        sample: it saw only nulls, or only part of the values). Returns that count (a floor for distinct), else 0."""
        seen = _seen_count(tail_of(r), long_of(r))
        return seen if seen > int(r["distinct"] or 0) else 0

    def odd(r):
        """Outliers of one table: odd tail values + outlier rows counted in Snowflake;
        0 = none found; -1 = nothing to check yet (no tail, no count)."""
        tail, n = tail_of(r), count_of(r)
        if tail is None and n is None:
            return -1
        o = outliers(profiles.get(_key(r), {}), tail, n)
        return len(o["values"]) + ((n or {}).get("outliers") or 0)
    tables, groups, rows = {}, defaultdict(list), load(work_dir)
    for r in rows:
        tables.setdefault(_key(r)[:3], len(tables))
        groups[r["column"]].append(r)
    linked = defaultdict(set)    # related column names
    for g in related_groups(work_dir, rows) or []:
        names = {k[3] for k in g["members"]}
        for n in names:
            linked[n] |= names - {n}
    policy, policy_problem = read_client_policy(work_dir)
    run_problems = _run_problems(work_dir)    # {(db, schema, table, column): "kind: why"} from the last Run on the tables page
    problems = issues(work_dir, rows)    # different entities across the tables of a name, or not PHI against the value rules

    items = []
    for column, rs in groups.items():
        review = [r for r in rs if r["status"] == "review"]
        lead = review or rs
        items.append({
            "column": column, "status": "review" if review else "auto",
            "decision": decisions.get(column, {}).get("decision", ""),
            "by": decisions.get(column, {}).get("by") or "", "suggest": suggestions.get(column, {}),
            "proposed": Counter(r["proposed"] for r in lead).most_common(1)[0][0] or "none",
            "reason": _shown_reason(lead), "source": lead[0]["source"], "comment": lead[0]["comment"],
            "type": "/".join(sorted({r["data_type"] for r in rs})),
            "distinct": max(max(int(r["distinct"] or 0), missed(r)) for r in rs),
            "stale_tables": sorted({tables[_key(r)[:3]] for r in rs    # the profile does not fit the values read later: the table changed
                                    if stale_reasons(profiles.get(_key(r), {}), tail_of(r), long_of(r), n_rows.get(_key(r)[:3]))}),
            "distinct_floor": max(int(r["distinct"] or 0) for r in rs) < max(missed(r) for r in rs),    # only a floor: the profile (a sample) saw fewer
            "tables": [tables[_key(r)[:3]] for r in rs],
            "gold_tables": [tables[_key(r)[:3]] for r in rs if covered(r)],    # tables where a gold map decides it
            "approved_tables": [tables[_key(r)[:3]] for r in rs if frozen(r) is not None],
            "approved": next((frozen(r) or "none" for r in rs if frozen(r) is not None), None),
            "approved_as": {tables[_key(r)[:3]]: frozen(r) or "none" for r in rs if frozen(r) is not None},    # per table: they can differ
            "now_as": {tables[_key(r)[:3]]: _now(r, sources, approved)[0] for r in rs},
            "proposals": {tables[_key(r)[:3]]: r["proposed"] or "none" for r in rs},    # per table: what the rules propose there    # per table: the entity it has now (None = undecided)
            "evidence": [r.get("evidence") or "" for r in rs],
            "outliers": [odd(r) for r in rs],
            "guard": [guard_of(r) for r in rs],    # per table: PHI Guard's counts (None = not asked)
            "policy": [client_policy_of(policy, r) for r in rs],
            "run_problem": [run_problems.get(_key(r)[:3] + (r["column"],), "") for r in rs],    # per table: what the last Run of it found    # per table: masked on purpose by the client ("" = not listed)    # per table, in the order of "tables"; -1 = no tail to check yet
            "conflict": any(k not in WARNINGS for k in problems.get(column, [])), "issues": problems.get(column, []), "related": len(linked[column])})    # per table, in the order of "tables"; "" = classified before it was kept
    items.sort(key=lambda d: (d["status"] != "review", d["reason"] if d["status"] == "review" else d["proposed"], d["column"]))
    return {"tables": [{"database": d, "schema": s, "table": t} for d, s, t in tables], "items": items,
            "waiting": _waiting(work_dir, tables),
            "policy": {"columns": len(policy), "found": sum(any(p) for p in (i["policy"] for i in items)), "problem": policy_problem}}


def _run_problems(work_dir):
    """The columns the last Run of each table (tables page, board.py) found a problem with:
    {(database, schema, table, column): "kind: why"}; the worst kind first when a column has several."""
    import board
    order = ["deid", "conflict", "undecided", "check BLOCK", "not changed", "verify BLOCK", "changed without an entity", "check WARN"]
    out = {}
    for path in glob.glob(os.path.join(work_dir, "board", "results", "*.json")):
        try:
            with open(path) as f:
                res = json.load(f)
        except (OSError, ValueError):
            continue
        key = tuple(os.path.basename(path)[:-5].split(".", 2))
        if len(key) != 3:
            continue
        found = sorted(res.get("problems") or board.problems(res), key=lambda p: order.index(p["kind"]) if p["kind"] in order else 9)
        for p in found:
            out.setdefault(key + (p["column"],), f"{p['kind']}: {p['why']}")
    return out


def _waiting(work_dir, tables):
    """The tables of the list (tables_selected.json) that are not in the review, each with why:
    [["MY_DB.MY_SCHEMA.MY_TABLE", why], ...]; why is "empty", "not found", "not profiled" or "not classified"."""
    from profiler import profile_path
    try:
        with open(os.path.join(work_dir, "tables_selected.json")) as f:
            chosen = json.load(f)
    except (OSError, ValueError):
        return []
    path = os.path.join(work_dir, "catalog", "tables.parquet")
    catalog = {(t["database"], t["schema"], t["table"]): t for t in pq.read_table(path).to_pylist()} if os.path.exists(path) else {}
    out = []
    for db, by in chosen.items():
        for schema, ts in by.items():
            for name in ts:
                key = (db, schema, name)
                if key in tables:
                    continue
                t = catalog.get(key)
                why = ("not found" if t is None else "empty" if t.get("rows") == 0
                       else "not classified" if os.path.exists(profile_path(work_dir, t)) else "not profiled")
                out.append([".".join(key), why])
    return out


def _now(r, sources, approved):
    """The entity one table's column has now ("none" = not PHI, None = undecided) and where it comes
    from: approval, table (a decision for this table only), decision, model, gold, rules or undecided."""
    frozen = approved.get(_table_key(r), {}).get(r["column"])
    if frozen is not None:
        return frozen or "none", "approval"
    entity, source = _settle(r, *sources)
    name = decision_name(r, sources[0])
    if source == "decision":
        source = "model" if name in sources[1] else "table" if name != r["column"] else source
    return (None if entity is None else entity or "none"), source


def detail(rows, profiles, work_dir=WORK_DIR, head=25, tail=20, scope=""):
    """
    The values of one column name (rows = its lines in mapping_review.csv, over all tables):
    most frequent values (head), least frequent values (tail), shapes, and a line per table.  (PHI)
    With few distinct values the tail is short or empty: it only holds values the head does not show.
    scope: "DB.SCHEMA.TABLE" or "DB.SCHEMA" = head, tail and shapes of those tables only ("" = all);
    the line per table always covers every table.
    """
    every = rows
    sources, approved = _sources(work_dir), read_approved(work_dir)
    now = lambda r: dict(zip(("now", "from"), _now(r, sources, approved)))
    catalog = os.path.join(work_dir, "catalog", "tables.parquet")
    n_rows = {(t["database"], t["schema"], t["table"]): t["rows"]
              for t in pq.read_table(catalog, columns=["database", "schema", "table", "rows"]).to_pylist()} if os.path.exists(catalog) else {}

    rows = [r for r in rows if not scope or _table_key(r) == scope or _table_key(r).startswith(scope + ".")]
    rare, wanted, computed = Counter(), 0, 0    # due: review columns, and automatic ones that tails(every=True) reached
    for r in rows:
        found = _read_tail(work_dir, r).get(r["column"])
        wanted, computed = wanted + (r["status"] == "review" or found is not None), computed + (found is not None)
        for value, n in found or []:
            rare[str(value)] += n
    top = _counts(profiles, rows, "top", 200).most_common(head)
    shown = {value for value, _ in top}    # a value already in the head is not repeated in the tail
    # Longest: every value known of each table (its longest values, head and tail), longest first. A table
    # whose longest value is in its head has no longest() list: its head holds its longest values already.
    long, once = {}, list({_key(r): r for r in rows}.values())    # a table listed twice counts once
    for r in once:
        p = profiles.get(_key(r), {})
        rule = outlier_rule(p, read_outlier_counts(work_dir, r).get(r["column"]))
        known = {}
        for v, c in [(str(v), c) for v, c in json.loads(p.get("top") or "[]") if v is not None] + \
                    [(str(v), c) for v, c in _read_tail(work_dir, r).get(r["column"]) or []]:
            known.setdefault(v, [c, len(v)])
        for v, c, length in read_longest(work_dir, r).get(r["column"]) or []:
            known[v] = [c, length]
        for v, (c, length) in known.items():
            old = long.get(v)
            why = outlier_why(v if length <= len(v) else v + " " * (length - len(v)), rule) if rule else ""    # the length of the whole value
            long[v] = [v, c + (old[1] if old else 0), length, why or (old[3] if old else "")]
    longest_due = sum(_wants_longest(profiles.get(_key(r), {}), now(r)["now"]) for r in once)
    longest_got = sum(r["column"] in read_longest(work_dir, r) for r in once)
    return {"head": top,
            "longest": sorted(long.values(), key=lambda x: (-x[2], x[0]))[:20],    # [value, count, length]
            "longest_tables": [longest_got, longest_due],
            "tail": sorted(((v, n) for v, n in rare.items() if v[:200] not in shown), key=lambda kv: (kv[1], kv[0]))[:tail],
            "tail_tables": [computed, wanted],    # in how many tables the tail is computed, of how many it is due
            "shapes": _counts(profiles, rows, "shapes").most_common(8),
            "scope": [len(rows), len(every)],    # head, tail and shapes come from this many of the tables
            "tables": [dict({k: r.get(k, "") for k in ("database", "schema", "table", "data_type", "null_pct", "distinct",
                                                       "status", "proposed", "reason", "evidence")}, **_looks(profiles.get(_key(r), {})),
                            rare=[[str(v)[:80], c] for v, c in (_read_tail(work_dir, r).get(r["column"]) or [])[:5]], **now(r),
                            outliers=outliers(profiles.get(_key(r), {}), _read_tail(work_dir, r).get(r["column"]),
                                              read_outlier_counts(work_dir, r).get(r["column"])),
                            rows=n_rows.get((r["database"], r["schema"], r["table"])),
                            stale=stale_reasons(profiles.get(_key(r), {}), _read_tail(work_dir, r).get(r["column"]),
                                                read_longest(work_dir, r).get(r["column"]), n_rows.get((r["database"], r["schema"], r["table"]))),
                            policy=client_policy_of(read_client_policy(work_dir)[0], r),
                            tail_n=(lambda n: n if n > int(r["distinct"] or 0) else 0)(_seen_count(_read_tail(work_dir, r).get(r["column"]),
                                                                                                    read_longest(work_dir, r).get(r["column"]))))    # >0: the profile (a sample) saw fewer values than the tail and the longest ones
                       for r in every]}


_SHAPE = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", "A" * 26 + "a" * 26 + "9" * 10)


def _classes(v):
    """Which kinds of characters a value has: letters (L), digits (9), spaces (s), other (.)."""
    return {"L" if ch.isalpha() else "9" if ch.isdigit() else "s" if ch.isspace() else "." for ch in v}


def outlier_rule(p, measured=None):
    """
    What counts as an outlier in one column of one table, or None when the column is not checked
    (no head values, or text anyway: spaces in 30% or more of the values).
      cut      a value longer than this is an outlier: Q3 + OUTLIER_IQR x (Q3 - Q1) of the lengths, measured
               in Snowflake by outlier_counts() (measured["cut"]); None until it is measured
      letters  True: a value with letters is an outlier (fewer than SHAPE_SHARE of the head values have letters)
      spaces   True: a value with a space inside is an outlier (fewer than SHAPE_SHARE of the values have one)
    The same rule is used by the review app (tail values), outlier_counts() (Snowflake) and deid.
    """
    top = [(str(v), c) for v, c in json.loads(p.get("top") or "[]") if v is not None]
    non_null = p.get("non_null") or 0
    if not top or not non_null:
        return None
    total = sum(c for _, c in top) or 1
    spaced = (p["n_space"] / non_null if p.get("n_space") is not None
              else sum(c for v, c in top if " " in v.strip()) / total)
    if spaced >= 0.3:
        return None
    lettered = sum(c for v, c in top if "L" in _classes(v)) / total
    return {"cut": (measured or {}).get("cut"), "usual": [((measured or {}).get("lengths") or {}).get(m) for m in ("p25", "p75")], "letters": lettered < SHAPE_SHARE, "lettered": lettered,
            "spaces": spaced < SHAPE_SHARE}


def outlier_why(v, rule):
    """Why one value is an outlier under rule ("" = it is not)."""
    why = []
    if rule["cut"] is not None and len(v) > rule["cut"]:
        lo, hi = rule["usual"]
        why.append(f"length {len(v)}" + (f", usual lengths {lo:g}-{hi:g}" if lo is not None and hi is not None else "")
                   + f", too long from {rule['cut'] + 1}")
    if rule["letters"] and "L" in _classes(v):
        why.append("letters, the head has none" if rule["lettered"] == 0 else f"letters, {rule['lettered']:.0%} of the head")
    if rule["spaces"] and "s" in _classes(v.strip()):
        why.append("has spaces")
    return ", ".join(why)


def outliers(p, tail, measured=None):
    """
    Values of the tail that do not look like the column (one table): a name or a sentence in an id
    column (see outlier_rule). measured = its line from outlier_counts() (lengths, counts) or None.
    Returns {"values": [[value, count, why]], "checked": bool, "counted": measured}.  (PHI: values)
    """
    rule = outlier_rule(p, measured)
    out = {"values": [], "checked": rule is not None, "counted": measured}
    for v, c in (tail or []) if rule else []:
        why = outlier_why(str(v), rule)
        if why:
            out["values"].append([str(v)[:200], c, why])
    return out


def _looks(p, n=2):
    """What the values of one table look like: its most common shapes with their share, and the most frequent value."""
    shapes = [(v, c) for v, c in json.loads(p.get("shapes") or "[]") if v is not None]
    top = [(str(v), c) for v, c in json.loads(p.get("top") or "[]") if v is not None]
    if not shapes:    # not a text column: the shapes of its most frequent values
        counts = Counter()
        for v, c in top:
            counts[v[:40].translate(_SHAPE)] += c
        shapes = counts.most_common()
    total = sum(c for _, c in shapes) or 1
    return {"looks": [[v, round(100 * c / total)] for v, c in sorted(shapes, key=lambda kv: -kv[1])[:n]],
            "example": top[0][0][:60] if top else "",
            "sample": [[v[:80], c] for v, c in top[:8]]}    # the most frequent values of this table, for the hover on its name


DOCUMENT_COLUMNS = "NOTE_TEXT, REPORT_TEXT"    # the columns that hold documents (set yours on the run page)
PATIENT_NAMES = r"(^|_)(PERSON_ID|PATIENT_ID|PAT_ID|EMPI|MRN|PATIENT_KEY|PERSON_KEY)($|_)"    # columns that may name the patient


def _hll_merge(states):
    """Merge Snowflake HLL_EXPORT states here (the max of each register), so one small state goes back to
    HLL_IMPORT instead of hundreds. Dense: {"dense": [registers]}; sparse: {"sparse": {"indices", "maxLzCounts"}}."""
    merged, precision = None, 12
    for s in states:
        s = json.loads(s) if isinstance(s, str) else s
        precision = s.get("precision", precision)
        if merged is None:
            merged = [0] * (1 << precision)
        if "dense" in s:
            merged = [max(a, b) for a, b in zip(merged, s["dense"])]
        else:
            for i, m in zip(s["sparse"]["indices"], s["sparse"]["maxLzCounts"]):
                merged[i] = max(merged[i], m)
    return json.dumps({"version": 4, "precision": precision, "dense": merged})


def _dist(cur, sql):
    """mean, median, min, max, p90 of the column n of a query (one row per patient)."""
    row = cur.execute(f"SELECT COUNT(*), AVG(n), MEDIAN(n), MIN(n), MAX(n), APPROX_PERCENTILE(n, 0.9), SUM(n) FROM ({sql})").fetchone()
    keys = ("patients", "mean", "median", "min", "max", "p90", "total")
    return {k: (None if v is None else round(float(v), 2)) for k, v in zip(keys, row)}


@connection.old_call
def dataset_stats(patient="", documents=DOCUMENT_COLUMNS, only_documents=False, work_dir=WORK_DIR, say=print):
    """
    Numbers about the whole data set, for a description of it (counts only: no values come out):
      1. tables, columns, rows, data cells (rows x columns) and filled cells (from the catalog and the profile: no query)
      2. patient columns: the candidates by name, with their tables and distinct counts (no query)
      3. patient="COL[, COL2]": distinct patients over every table with one of these columns (HyperLogLog
         in Snowflake, about 1-2% error), and records per patient per table
      4. documents: the rows with text in the document columns (documents="FINDING, ..."; empty = the
         columns decided free_text / rule_based_free_text), per table,
         and documents per patient (mean, median, min, max, p90) where the table has a patient column.
         A document table without a patient column reaches one by a join: its id column (the one with the
         most distinct values, e.g. an event id) found in a table that has the patient column (the bridge)
      only_documents=True: skips 3 (the patients of every table: slow on big tables)
    Writes <work_dir>/stats/dataset_stats_<time>.md: the summary first (numbers only), then the tables (names: VM only).
    """
    from profiler import _q, table_sql
    n_rows = {(t["database"], t["schema"], t["table"]): t for t in pq.read_table(os.path.join(work_dir, "catalog", "tables.parquet")).to_pylist()}
    rows = load(work_dir)
    sources, approved = _sources(work_dir), read_approved(work_dir)
    by_table = defaultdict(list)
    for r in rows:
        by_table[r["database"], r["schema"], r["table"]].append(r)
    out, detail = [], []
    say_out = lambda line="": (out.append(line), say(line))

    # 1. sizes
    base = {k: v for k, v in by_table.items() if (n_rows.get(k) or {}).get("table_type") != "VIEW"}
    n = lambda k: (n_rows.get(k) or {}).get("rows") or 0
    cells = sum(n(k) * len(rs) for k, rs in base.items())
    filled = sum(n(k) * (1 - float(r["null_pct"] or 0) / 100) for k, rs in base.items() for r in rs if r["null_pct"] not in ("", None))
    say_out("## Size (base tables, views left out)")
    say_out(f"- tables: {len(base):,} (and {len(by_table) - len(base):,} views)")
    say_out(f"- columns: {sum(map(len, base.values())):,}")
    say_out(f"- rows: {sum(n(k) for k in base):,}")
    say_out(f"- data cells (rows x columns): {cells:,}")
    say_out(f"- filled cells (not null, from the sampled profile): {int(filled):,}")
    say_out(f"- columns by data type: " + ", ".join(f"{t} {c:,}" for t, c in Counter(r["data_type"] for rs in base.values() for r in rs).most_common()))

    # 2. patient columns
    cand = defaultdict(list)
    for k, rs in base.items():
        for r in rs:
            if re.search(PATIENT_NAMES, r["column"].upper()):
                cand[r["column"]].append(r)
    detail.append("## Patient column candidates (by name)")
    detail.append("| column | tables | rows in them | most distinct in one table |")
    detail.append("|---|---:|---:|---:|")
    for c, rs in sorted(cand.items(), key=lambda kv: -len(kv[1]))[:40]:
        detail.append(f"| {c} | {len(rs):,} | {sum(n(_key(r)[:3]) for r in rs):,} | {max(int(r['distinct'] or 0) for r in rs):,} |")
    if not patient:
        say(f"{len(cand)} patient column candidates by name (column: tables, most distinct in one table):")
        for c, rs in sorted(cand.items(), key=lambda kv: -len(kv[1]))[:15]:
            say(f"  {c}: {len(rs):,} tables, {max(int(r['distinct'] or 0) for r in rs):,} distinct")
        say("run again with the patient column in the field (several: comma separated)")

    pcols = [p.strip().upper() for p in (patient or "").split(",") if p.strip()]
    ptab = {k: next(r["column"] for r in rs if r["column"].upper() in pcols) for k, rs in base.items() if any(r["column"].upper() in pcols for r in rs)}
    dcols = [d.strip().upper() for d in (documents or "").split(",") if d.strip()]
    is_doc = (lambda r: r["column"].upper() in dcols) if dcols else (lambda r: (_now(r, sources, approved)[0] or "") in TEXT_ENTITIES)
    text_cols = {k: [r["column"] for r in rs if is_doc(r)] for k, rs in base.items()}
    text_cols = {k: v for k, v in text_cols.items() if v}
    dtype = {(k, r["column"]): (r["data_type"] or "").upper() for k, rs in base.items() for r in rs}
    names_of = {k: {r["column"].upper(): r["column"] for r in rs} for k, rs in base.items()}

    with connection.connect() as conn, conn.cursor() as cur:
        # 3. patients
        if pcols and not only_documents:
            say_out()
            say_out(f"## Patients ({', '.join(pcols)})")
            if not ptab:
                say_out("- no table has these columns")
            hlls, per = [], []
            for i, (k, c) in enumerate(sorted(ptab.items(), key=lambda kv: n(kv[0])), 1):
                src = table_sql(*k, work_dir)
                say(f"[{i}/{len(ptab)}] patients: {'.'.join(k)} ({n(k):,} rows) ...")
                start = time.time()
                try:    # one HLL pass: its estimate is the distinct count, its export goes to the merge
                    total, filled_p, dist, h = cur.execute(
                        f"SELECT t, f, HLL_ESTIMATE(a), HLL_EXPORT(a) FROM (SELECT COUNT(*) AS t, COUNT({_q(c)}) AS f, "
                        f"HLL_ACCUMULATE({_q(c)}::VARCHAR) AS a FROM {src})").fetchone()
                    hlls.append(h if isinstance(h, str) else json.dumps(h))
                    per.append((k, c, int(total), int(filled_p), int(dist)))
                except Exception as e:
                    per.append((k, c, None, None, f"failed: {str(e)[:120]}"))
                say(f"    done in {time.time() - start:.0f} s")
            if hlls:
                together = cur.execute(f"SELECT HLL_ESTIMATE(HLL_IMPORT(PARSE_JSON($${_hll_merge(hlls)}$$)))").fetchone()[0]
                biggest = max((p for p in per if isinstance(p[4], int)), key=lambda p: p[4])
                say_out(f"- distinct patients over {len(hlls):,} tables: about {int(together):,}")
                say_out(f"- in the table with the most: {biggest[4]:,}")
                good = [p for p in per if isinstance(p[4], int) and p[4]]
                ratios = sorted(p[3] / p[4] for p in good)
                if ratios:
                    say_out(f"- records per patient, per table (rows with a patient / its distinct patients): median {ratios[len(ratios) // 2]:,.1f}, "
                            f"min {ratios[0]:,.1f}, max {ratios[-1]:,.1f}")
                    say_out(f"- structured records with a patient, all tables: {sum(p[3] for p in good):,} = about {sum(p[3] for p in good) / int(together):,.0f} per patient")
            detail += ["", "## Patients per table", "| table | patient column | rows | rows with a patient | distinct patients |", "|---|---|---:|---:|---:|"]
            detail += [f"| {'.'.join(k)} | {c} | {t if t is None else f'{t:,}'} | {f if f is None else f'{f:,}'} | {d if not isinstance(d, int) else f'{d:,}'} |" for k, c, t, f, d in per]

        # 4. documents
        say_out()
        say_out(f"## Documents ({', '.join(dcols) if dcols else 'columns decided ' + ' / '.join(TEXT_ENTITIES)})")
        if dcols:
            seen_names = {c.upper() for cs in text_cols.values() for c in cs}
            missing = [d for d in dcols if d not in seen_names]
            if missing:
                say_out(f"- not found in any table: {', '.join(missing)}")
        # a document table without the patient column: join it to a table that has it, by a shared id column
        distinct_of = {(k, r["column"].upper()): int(float(r["distinct"] or 0)) for k, rs in base.items() for r in rs}
        bridge = {}
        for k in (text_cols if pcols else ()):
            if k in ptab:
                continue
            keys = sorted((c for c in names_of[k] if c.endswith("_ID") and not c.startswith(("UPDT", "CREATE", "UPDATE", "INSERT", "LOAD", "BATCH"))),
                          key=lambda c: -distinct_of.get((k, c), 0))
            for c in keys:
                hosts = [b for b in ptab if c in names_of[b]]
                if hosts:    # the same database and schema first, then the biggest
                    b = max(hosts, key=lambda b: (b[:2] == k[:2], n(b)))
                    bridge[k] = (names_of[k][c], b, names_of[b][c], ptab[b])
                    detail.append(f"- patients of {'.'.join(k)}: by {c} through {'.'.join(b)}.{ptab[b]}")
                    say(detail[-1])
                    break
            else:
                detail.append(f"- patients of {'.'.join(k)}: no id column shared with a table that has " + ", ".join(pcols))
                say(detail[-1])
        docs, union, blob = [], [], Counter()
        for i, (k, cs) in enumerate(sorted(text_cols.items(), key=lambda kv: n(kv[0])), 1):
            # a binary column (the blobs: compressed notes) is filled when it has bytes; a long blob is cut in parts
            # (BLOB_SEQ_NUM 1, 2, ...): only the first part counts as a document, the bytes of every part count
            binary = [c for c in cs if "BINARY" in dtype.get((k, c), "")]
            texts = [c for c in cs if c not in binary]
            # a blob is not read (that would scan every byte of it): not null = a document, its size from BLOB_LENGTH
            filled = [f"NULLIF(TRIM({_q(c)}::VARCHAR), '') IS NOT NULL" for c in texts] + [f"{_q(c)} IS NOT NULL" for c in binary]
            seq, blen = names_of[k].get("BLOB_SEQ_NUM"), names_of[k].get("BLOB_LENGTH")
            any_text = "(" + " OR ".join(filled) + ")" + (f" AND COALESCE({_q(seq)}, 1) <= 1" if binary and seq else "")
            src = table_sql(*k, work_dir)
            sums = [f"SUM({' + '.join(f'COALESCE(LEN({_q(c)}), 0)' for c in texts) or '0'})",
                    "NULL",    # the stored bytes of the blobs: left out, it reads them all
                    f"SUM(IFF(COALESCE({_q(seq)}, 1) <= 1, {_q(blen)}, 0))" if binary and blen and seq else
                    f"SUM({_q(blen)})" if binary and blen else "NULL",
                    f"COUNT_IF(COALESCE({_q(seq)}, 1) > 1)" if binary and seq else "0",
                    f"COUNT(DISTINCT IFF({any_text}, {_q(ptab[k])}, NULL))" if k in ptab else "NULL"]    # patients with a document here
            say(f"[{i}/{len(text_cols)}] documents: {'.'.join(k)} ({n(k):,} rows) ...")
            started = time.time()
            try:
                d, chars, nbytes, plain, parts, pats = cur.execute(f"SELECT COUNT_IF({any_text}), {', '.join(sums)} FROM {src}").fetchone()
                docs.append((k, cs, int(d or 0), int(chars or 0) + int(plain or 0), None if pats is None else int(pats)))    # a blob: its BLOB_LENGTH
                if binary:
                    blob["tables"] += 1
                    blob["docs"] += int(d or 0)
                    blob["bytes"] += int(nbytes or 0)    # 0: not counted (see above)
                    blob["plain"] += int(plain or 0)
                    blob["parts"] += int(parts or 0)
                    blob["known"] += plain is not None
                if k in ptab:
                    union.append(f"SELECT {_q(ptab[k])}::VARCHAR AS p, COUNT(*) AS n FROM {src} WHERE ({any_text}) AND {_q(ptab[k])} IS NOT NULL GROUP BY 1")
                if k in bridge:    # the patients through the bridge: its distinct (id, patient) pairs
                    c, b, bc, bp = bridge[k]
                    say(f"    patients by {c} through {'.'.join(b)} ...")
                    pairs = (f"(SELECT DISTINCT {_q(bc)} AS bid_, {_q(bp)}::VARCHAR AS bp_ FROM {table_sql(*b, work_dir)} "
                             f"WHERE {_q(bc)} IS NOT NULL AND {_q(bp)} IS NOT NULL)")
                    per_pat = f"SELECT x.bp_ AS p, COUNT(*) AS n FROM {src} d JOIN {pairs} x ON d.{_q(c)} = x.bid_ WHERE {any_text} GROUP BY 1"
                    pats = cur.execute(f"SELECT COUNT(*) FROM ({per_pat})").fetchone()[0]
                    docs[-1] = (k, cs, docs[-1][2], docs[-1][3], int(pats or 0))
                    union.append(per_pat)
            except Exception as e:
                if docs and docs[-1][0] == k:
                    docs[-1] = docs[-1][:4] + (f"failed: {str(e)[:120]}",)
                else:
                    docs.append((k, cs, None, f"failed: {str(e)[:120]}", None))
            say(f"    done in {time.time() - started:,.0f} s")
        good = [x for x in docs if x[2] is not None]
        total_docs = sum(x[2] for x in good)
        say_out(f"- text columns: {sum(len(cs) for cs in text_cols.values()):,} in {len(text_cols):,} tables")
        say_out(f"- documents (rows with text in one of them): {total_docs:,}")
        if total_docs:
            say_out(f"- characters in the text columns: {sum(x[3] for x in good):,}")
        if blob["tables"]:
            say_out(f"- of them blobs (binary, most of them compressed): {blob['docs']:,} documents in {blob['tables']:,} tables; "
                    f"{blob['parts']:,} more parts of long blobs"
                    + (f"; uncompressed (BLOB_LENGTH of the first parts): {blob['plain']:,} bytes, mean {blob['plain'] / max(blob['docs'], 1):,.0f} per document" if blob["known"] else ""))
        if union:
            try:
                s = _dist(cur, "SELECT p, SUM(n) AS n FROM (" + " UNION ALL ".join(union) + ") GROUP BY p")
                say_out(f"- documents per patient ({len(union)} of the {len(text_cols)} tables reach a patient{f', {len(bridge)} by a join' if bridge else ''}; {s['patients']:,.0f} patients with a document): "
                        f"mean {s['mean']}, median {s['median']}, min {s['min']:,.0f}, max {s['max']:,.0f}, p90 {s['p90']}")
            except Exception as e:
                say_out(f"- documents per patient: failed: {str(e)[:200]}")
        elif not pcols:
            say_out("- documents per patient: give the patient column (patient=...) to count them")
        detail += ["", "## Documents per table", "| table | text columns | documents | characters | distinct patients | documents per patient |",
                   "|---|---|---:|---:|---:|---:|"]
        detail += [f"| {'.'.join(k)} | {', '.join(cs)} | {'' if d is None else f'{d:,}'} | {ch if isinstance(ch, str) else f'{ch:,}'} | "
                   + ("" if p is None else p if isinstance(p, str) else f"{p:,}") + (" (join)" if k in bridge and isinstance(p, int) else "") + " | "
                   + (f"{d / p:,.1f}" if isinstance(p, int) and p and d else "") + " |" for k, cs, d, ch, p in docs]
        if not pcols:
            detail.append("\n(distinct patients: run with the patient column)")
        elif any(k not in ptab and k not in bridge for k in text_cols):
            detail.append("\n(distinct patients empty: the table has none of the patient columns " + ", ".join(pcols) + ")")

    folder = os.path.join(work_dir, "stats")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"dataset_stats_{time.strftime('%Y%m%d_%H%M%S')}.md")
    with open(path, "w") as f:
        f.write("# Data set numbers\n\nThe summary has numbers only; the parts after it name tables (keep them on this machine).\n\n"
                + "\n".join(out) + "\n\n---\n\n" + "\n".join(detail) + "\n")
    say(f"written: {path}")
    return path


def summary(work_dir=WORK_DIR):
    """Break the review columns down by reason, and count the tables that are ready for deid."""
    rows = load(work_dir)
    review = [r for r in rows if r["status"] == "review"]

    names = defaultdict(set)
    for r in review:
        names[r["source"], _kind(r)].add(r["column"])
    print(f"{'columns':>8} {'names':>6}  source    reason")
    for (source, reason), n in Counter((r["source"], _kind(r)) for r in review).most_common():
        print(f"{n:>8} {len(names[source, reason]):>6}  {source:<9} {reason}")
    print(f"other tables disagree on the same column name: {sum('; other tables' in r['reason'] for r in review)}")
    print("review, by type:", dict(Counter(r["data_type"] for r in review).most_common()))

    tables = defaultdict(list)
    for r in rows:
        tables[r["database"], r["schema"], r["table"]].append(r)
    blocked = sum(any(r["status"] == "review" for r in t) for t in tables.values())
    free_text = sum(any(r["proposed"] == "free_text" for r in t) for t in tables.values())
    print(f"tables: {len(tables)} total, {len(tables) - blocked} with nothing to review, "
          f"{free_text} with a free_text column")


def shapes(contains, work_dir=WORK_DIR, n=15):
    """
    Most frequent value shapes ("99/99/9999", "Aaaa Aaaa") of the review columns whose
    reason contains the given text. Shapes show the format only, never a real value.
    """
    rows = [r for r in load(work_dir) if r["status"] == "review" and contains in r["reason"]]
    total = _counts(_profiles(work_dir), rows, "shapes")
    print(f"{len(rows)} columns, {sum(total.values()):,} values")
    for shape, count in total.most_common(n):
        print(f"{count:>14,}  {shape}")


def _decisions_path(work_dir):
    return os.path.join(work_dir, "mapping", "decisions.csv")


def _read_decisions(work_dir):
    path = _decisions_path(work_dir)
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def gold_path(work_dir):
    return os.path.join(work_dir, "mapping", "gold.json")


def read_gold(work_dir=WORK_DIR):
    """{TABLE: {COLUMN: entity}} of the adopted hand-made maps (evaluate.adopt); empty if none."""
    if not os.path.exists(gold_path(work_dir)):
        return {}
    with open(gold_path(work_dir)) as f:
        return json.load(f)


def gold_entity(r, gold):
    """
    What the adopted gold map decides for one line of mapping_review.csv, or None when it
    has no say. What a gold map calls PHI is always taken. Where it says "not PHI" but the
    values say otherwise, it has no say: a column that is a date by its type or values, or
    long free text, keeps the automatic proposal, and a column whose values look like
    person names goes to review. (The old maps were made from column names only.)
    """
    g = gold.get(r["table"].upper(), {}).get(r["column"].upper())
    if g == "" and r["proposed"] and r["source"] in ("value", "name+value"):
        if r["status"] == "auto" or r["proposed"] in ("name", "first_name", "middle_name", "last_name", "free_text"):
            return None
    return g


def suggestions_path(work_dir):
    return os.path.join(work_dir, "mapping", "suggestions.json")


def read_suggestions(work_dir=WORK_DIR):
    """{column: {"llm": {...}, "learned": {...}}} written by suggest.py; empty if it has not run."""
    path = suggestions_path(work_dir)
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return json.load(f)


def approved_path(work_dir):
    return os.path.join(work_dir, "mapping", "approved.json")


def read_approved(work_dir=WORK_DIR):
    """{"DB.SCHEMA.TABLE": {column: entity}}: the columns that are approved (final); empty if none."""
    if not os.path.exists(approved_path(work_dir)):
        return {}
    with open(approved_path(work_dir)) as f:
        return json.load(f)


def forget_approvals(table_key, columns, work_dir=WORK_DIR):
    """Remove the approvals of these columns of one table ("DB.SCHEMA.TABLE"): they wait for a new approval.
    profile() calls it for the columns that are new in the table or gone from it since the last profile, so that a
    column that comes back is looked at again instead of taking an old approval. Returns the removed names."""
    approved = read_approved(work_dir)
    cols = approved.get(table_key, {})
    removed = sorted(c for c in columns if c in cols)
    if removed:
        for c in removed:
            del cols[c]
        _write_approved(approved, work_dir)
    return removed


def _write_approved(approved, work_dir):
    path = approved_path(work_dir)
    with open(path + ".tmp", "w") as f:
        json.dump({t: cols for t, cols in approved.items() if cols}, f, indent=1)
    os.replace(path + ".tmp", path)


def _table_key(r):
    return f"{r['database']}.{r['schema']}.{r['table']}"


def _sources(work_dir):
    """What _settle needs: the decisions, which of them the models made, and the gold maps."""
    lines = [d for d in _read_decisions(work_dir) if d["decision"].strip()]
    decisions = {d["column"]: d["decision"].strip().lower() for d in lines}
    bad = {c: d for c, d in decisions.items() if d not in ENTITIES + ("ok", "none", "drop")}
    if bad:
        raise ValueError(f"unknown decisions: {bad}")
    return decisions, {d["column"] for d in lines if d.get("by") == "model"}, read_gold(work_dir)


def decision_name(r, decisions):
    """The line of decisions.csv that holds the decision of this table's column: DB.SCHEMA.TABLE.COLUMN
    (one table, as the review app writes it), TABLE.COLUMN (older lines, by hand), else the column name."""
    for name in (f"{_table_key(r)}.{r['column']}", f"{r['table']}.{r['column']}"):
        if name in decisions:
            return name
    return r["column"]


def _settle(r, decisions, by_model, gold):
    """
    The entity of one line of mapping_review.csv as things stand, and where it comes from:
    (entity, "decision" | "gold" | "rules"), or (None, "undecided"). "" means not PHI.
    Order: your decision, gold map, model decision, rules.
    """
    name = decision_name(r, decisions)
    d, g = decisions.get(name), gold_entity(r, gold)
    if g is not None and (d is None or name in by_model):
        return g, "gold"
    if d is None:
        return (None, "undecided") if r["status"] == "review" else (r["proposed"], "rules")
    return (r["proposed"] if d == "ok" else "" if d == "none" else d), "decision"


def approve(columns=None, table=None, work_dir=WORK_DIR, undo=False):
    """
    Mark columns as approved: final, not to be looked at again. The entity a column has now
    is frozen per table; later changes of the rules, the models or the gold maps do not
    touch it. Only a new decision of your own on that column removes the approval.
      columns : column names (None = every column)
      table   : "DB.SCHEMA.TABLE" or a list of them (None = every table)
      undo    : remove the approval instead
    A column that is still undecided cannot be approved, nor one whose related columns (or the
    same name in other tables) have another entity: approving it would freeze the difference.
    Returns (approved or removed, skipped as undecided, skipped as in conflict).
    """
    approved, columns = read_approved(work_dir), None if columns is None else set(columns)
    sources, done, skipped, clashing = _sources(work_dir), 0, 0, set()
    tables = None if not table else {table} if isinstance(table, str) else set(table)
    rows = load(work_dir)
    clash = set() if undo else {c for c, kinds in issues(work_dir, rows).items() if set(kinds) & set(DIFFERENCES)}
    for r in rows:
        key = _table_key(r)
        if (tables is not None and key not in tables) or (columns is not None and r["column"] not in columns):
            continue
        if undo:
            done += approved.get(key, {}).pop(r["column"], None) is not None
            continue
        entity, _ = _settle(r, *sources)
        if r["column"] in clash:
            clashing.add(r["column"])
        elif entity is None:
            skipped += 1
        elif r["column"] not in approved.get(key, {}):
            approved.setdefault(key, {})[r["column"]] = entity
            done += 1
    _write_approved(approved, work_dir)
    return done, skipped, len(clashing)


def _no_nul(lines):
    """csv cannot write the NUL character, and some values hold it."""
    return [{k: v.replace("\x00", "") if isinstance(v, str) else v for k, v in d.items()} for d in lines]


def save_decision(column, decision, work_dir=WORK_DIR, by=""):
    """Store one decision in decisions.csv ("" clears it). Used by the review app."""
    decision = decision.strip().lower()
    if decision and decision not in ENTITIES + ("ok", "none"):
        raise ValueError(f"unknown decision: {decision}")
    lines = _read_decisions(work_dir)
    for d in lines:
        if d["column"] == column:
            d["decision"], d["by"] = decision, by
            break
    else:
        lines.append({"decision": decision, "column": column, "by": by})
    path = _decisions_path(work_dir)
    with open(path + ".tmp", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DECISION_FIELDS, extrasaction="ignore", restval="")
        w.writeheader()
        w.writerows(_no_nul(lines))
    os.replace(path + ".tmp", path)
    if by != "model":    # your own new decision goes before an approval
        approved = read_approved(work_dir)
        removed = [cols.pop(column, None) for cols in approved.values()]    # every table: any() would stop at the first
        if any(e is not None for e in removed):
            _write_approved(approved, work_dir)
        if "." not in column:    # a decision for the whole name replaces the decisions of single tables
            _write_decisions([d for d in _read_decisions(work_dir) if not d["column"].endswith("." + column)], work_dir)


def _write_decisions(lines, work_dir):
    path = _decisions_path(work_dir)
    with open(path + ".tmp", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DECISION_FIELDS, extrasaction="ignore", restval="")
        w.writeheader()
        w.writerows(_no_nul(lines))
    os.replace(path + ".tmp", path)


def save_table_decision(table, column, decision, work_dir=WORK_DIR):
    """
    A decision for one table only: a DB.SCHEMA.TABLE.COLUMN line in decisions.csv ("" clears it),
    which goes before the decision for the whole name. The approval of that column there is removed.
      table : "DB.SCHEMA.TABLE"
    """
    name = f"{table}.{column}"
    decision = decision.strip().lower()
    if decision and decision not in ENTITIES + ("none",):
        raise ValueError(f"unknown decision: {decision}")
    lines = [d for d in _read_decisions(work_dir) if d["column"] != name]
    if decision:
        lines.append({"decision": decision, "column": name, "by": ""})
    _write_decisions(lines, work_dir)
    approved = read_approved(work_dir)
    removed = [cols.pop(column, None) for key, cols in approved.items() if key == table]
    if any(e is not None for e in removed):
        _write_approved(approved, work_dir)


def decide_tables(column, tables, decision, work_dir=WORK_DIR):
    """
    One decision for some tables of a column only: a DB.SCHEMA.TABLE.COLUMN line each, which goes
    before the decision for the whole name. Used by the review app when a table or a schema is chosen.
      tables   : ["DB.SCHEMA.TABLE", ...]
      decision : an entity, "none", "ok" (= each table its own proposal) or "" (= back to the decision for the name)
    The approvals of the column in those tables are removed. Returns the number of tables.
    """
    decision = decision.strip().lower()
    if decision and decision not in ENTITIES + ("none", "ok"):
        raise ValueError(f"unknown decision for one table: {decision}")
    tables = set(tables)
    rows = {_table_key(r): r for r in load(work_dir) if r["column"] == column and _table_key(r) in tables}
    want = {f"{key}.{column}": (r["proposed"] or "none") if decision == "ok" else decision for key, r in rows.items()}
    lines = [d for d in _read_decisions(work_dir) if d["column"] not in want]
    lines += [{"decision": e, "column": name, "by": ""} for name, e in want.items() if e]
    _write_decisions(lines, work_dir)
    approved = read_approved(work_dir)
    for key in rows:
        approved.get(key, {}).pop(column, None)
    _write_approved(approved, work_dir)
    return len(rows)


def settle_old_approvals(column, keep, work_dir=WORK_DIR):
    """
    The tables of a column whose approval differs from your decision ("old approval"):
      keep=True : the approval stays and becomes that table's own decision (a DB.SCHEMA.TABLE.COLUMN line),
                  so the difference is on purpose: what the app shows now does not change
      keep=False: the approval is removed there, your decision counts
    Returns the number of tables.
    """
    stale = [s for s in approval_issues(work_dir)[0] if s[1] == column]
    if keep:
        names = {f"{key}.{column}": frozen or "none" for key, _, frozen, _ in stale}
        lines = [d for d in _read_decisions(work_dir) if d["column"] not in names]
        lines += [{"decision": e, "column": n, "by": ""} for n, e in names.items()]
        _write_decisions(lines, work_dir)
    else:
        approved = read_approved(work_dir)
        for key, _, _, _ in stale:
            approved.get(key, {}).pop(column, None)
        _write_approved(approved, work_dir)
    return len(stale)


def decide_proposals(column, tables=None, work_dir=WORK_DIR):
    """
    Each table gets its own proposal as its decision (a DB.SCHEMA.TABLE.COLUMN line each), instead of
    one entity for the whole name: date where the rules say date, timestamp where they say timestamp.
    Every table gets the line, so the difference between tables is on purpose (not "approved differently");
    only the tables whose entity changes lose their approval.
      tables : "DB.SCHEMA.TABLE" names to do (None = every table with this column)
    Returns the number of tables whose entity changed.
    """
    sources, approved = _sources(work_dir), read_approved(work_dir)
    want, changed = {}, set()
    for r in load(work_dir):
        key = _table_key(r)
        if r["column"] != column or (tables is not None and key not in tables):
            continue
        proposal = r["proposed"] or "none"
        want[f"{key}.{column}"] = proposal
        if (_now(r, sources, approved)[0] or "none") != proposal:    # date and timestamp count as different here
            changed.add(key)
    if not want:
        return 0
    lines = [d for d in _read_decisions(work_dir) if d["column"] not in want]
    lines += [{"decision": e, "column": name, "by": ""} for name, e in want.items()]
    _write_decisions(lines, work_dir)
    for key in changed:
        approved.get(key, {}).pop(column, None)
    _write_approved(approved, work_dir)
    return len(changed)


def export(work_dir=WORK_DIR, top=8):
    """
    Write decisions.csv: one line per column name in review, with the proposal, the reason,
    the column comment, value shapes and the most frequent values. Decisions already
    filled in are kept, so it is safe to run again after classify().
    """
    old = _read_decisions(work_dir)
    done = {d["column"]: d["decision"] for d in old}
    who = {d["column"]: d.get("by") or "" for d in old}
    profiles = _profiles(work_dir)
    groups = defaultdict(list)
    for r in load(work_dir):
        if r["status"] == "review":
            groups[r["column"]].append(r)

    lines = []
    for column, rs in groups.items():
        lines.append({
            "decision": done.get(column, ""), "by": who.get(column, ""), "column": column, "tables": len(rs),
            "type": "/".join(sorted({r["data_type"] for r in rs})),
            "distinct": max(int(r["distinct"] or 0) for r in rs),
            "proposed": Counter(r["proposed"] for r in rs).most_common(1)[0][0] or "none",
            "reason": _kind(rs[0]), "comment": rs[0]["comment"],
            "shapes": " | ".join(s for s, _ in _counts(profiles, rs, "shapes").most_common(3)),
            "top_values": " | ".join(v for v, _ in _counts(profiles, rs, "top").most_common(top))})
    lines.sort(key=lambda d: (d["reason"], d["column"]))
    lines += [d for d in old if d["column"] not in groups and d["decision"]]    # table-specific lines, changed automatic columns

    path = _decisions_path(work_dir)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DECISION_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(_no_nul(lines))
    print(f"{len(lines)} lines, {sum(bool(d['decision']) for d in lines)} already decided -> {path}")


# ---------------------------------------------------------------------------
# related columns: the same key in several tables must get the same entity, or the tables no
# longer join after deid. The relations come from the explore page (explore.build()).
# ---------------------------------------------------------------------------
NO_JOIN = ("read together",)    # queries that read both tables: says nothing about which columns join


def relations(work_dir=WORK_DIR):
    """
    [(side, side, evidence)] with side = (database, schema, table, COLUMN in upper case), from
    <work_dir>/explore/explore.json. None when explore.build() has not run.
    """
    import explore

    data = explore._data(work_dir)
    if not data:
        return None
    t = data["tables"]
    side = lambda i, c: (t[i]["database"], t[i]["schema"], t[i]["table"], c.strip().strip('"').upper())
    out = []
    for a, b, column, evidence, _ in data["edges"]:
        if evidence not in NO_JOIN:
            x, _, y = column.partition(" = ")
            out.append((side(a, x), side(b, y or x), evidence))
    return out


def entities(work_dir=WORK_DIR, rows=None):
    """{(database, schema, table, column): entity} as build_map() writes it; None = not decided yet."""
    decisions, by_model, gold = _sources(work_dir)
    approved = read_approved(work_dir)
    out = {}
    for r in load(work_dir) if rows is None else rows:
        entity = approved.get(_table_key(r), {}).get(r["column"])
        out[_key(r)] = entity if entity is not None else _settle(r, decisions, by_model, gold)[0]
    return out


def _same(entity):
    """Entities that still join: "" and "none" are both not PHI, date and timestamp are both shifted."""
    return "" if entity in ("", "none") else "timestamp" if entity == "date" else entity


def related_groups(work_dir=WORK_DIR, rows=None):
    """
    The columns that hold the same key, joined over the relations: a list of groups, each
    {"members": [(database, schema, table, column)], "entities": {member: entity}, "conflict": bool}.
    Only columns of the review file, only groups of two or more. None when explore.build() has not run.
    conflict = the decided members do not all have the same entity (see _same).
    """
    rels = relations(work_dir)
    if rels is None:
        return None
    rows = load(work_dir) if rows is None else rows
    known = {(r["database"], r["schema"], r["table"], r["column"].upper()): _key(r) for r in rows}
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, _ in rels:
        if a in known and b in known:
            parent[find(known[a])] = find(known[b])
    members = defaultdict(list)
    for k in list(parent):
        members[find(k)].append(k)
    entity = entities(work_dir, rows)
    out = []
    for ks in members.values():
        if len(ks) > 1:
            ks.sort()
            kinds = {_same(entity[k]) for k in ks if entity[k] is not None}
            out.append({"members": ks, "entities": {k: entity[k] for k in ks}, "conflict": len(kinds) > 1})
    out.sort(key=lambda g: (not g["conflict"], -len(g["members"])))
    return out


def related(column, work_dir=WORK_DIR):
    """
    For the review app: the other columns in the groups of one column name, one line per
    (column name, entity) with the tables, and whether that group has a conflict.
    """
    found = related_groups(work_dir)
    if found is None:
        return None
    lines, conflict = defaultdict(list), False
    for g in found:
        if any(k[3] == column for k in g["members"]):
            conflict |= g["conflict"]
            for k in g["members"]:
                lines[k[3], g["entities"][k]].append(f"{k[1]}.{k[2]}")
    return {"conflict": conflict,
            "columns": [{"column": c, "entity": e, "tables": sorted(t)} for (c, e), t in sorted(lines.items(), key=lambda kv: (kv[0][0] != column, kv[0][0]))]}


def approval_issues(work_dir=WORK_DIR, rows=None):
    """
    Decisions and approvals that would give the tables of one column name different entities:
      stale : [(table key, column, approved entity, what your decision says now)]: an approval
              that a later decision of yours should have removed (a bug removed it in one table only)
      mixed : {column: {entity: {table keys}}}: the same name approved differently in different tables;
              a table with a decision for that table only (DB.SCHEMA.TABLE.COLUMN) that matches its approval is
              different on purpose and does not count
      split : {column: {proposals}}: decided "ok" (accept the proposal) while the proposal differs
              between tables, so "ok" means another entity in each
    """
    decisions, by_model, gold = _sources(work_dir)
    approved = read_approved(work_dir)
    stale, per_name, ok_split = [], defaultdict(lambda: defaultdict(set)), defaultdict(set)
    for r in load(work_dir) if rows is None else rows:
        if decisions.get(r["column"]) == "ok":
            ok_split[r["column"]].add(_same(r["proposed"]))
        key = _table_key(r)
        frozen = approved.get(key, {}).get(r["column"])
        if frozen is None:
            continue
        name = decision_name(r, decisions)
        on_purpose = name != r["column"] and name in decisions and name not in by_model and \
            _same(_settle(r, decisions, by_model, gold)[0]) == _same(frozen)
        if not on_purpose:
            per_name[r["column"]][_same(frozen)].add(key)
        if name in decisions and name not in by_model:
            entity, _ = _settle(r, decisions, by_model, gold)
            if _same(entity) != _same(frozen):
                stale.append((key, r["column"], frozen, f"ok -> {entity or 'none'}" if decisions[name] == "ok" else entity or "none"))
    return (stale, {c: e for c, e in per_name.items() if len(e) > 1},
            {c: e for c, e in ok_split.items() if len(e) > 1})


NOT_PHI_ENTITIES = ("", "none")
DIFFERENCES = ("related", "approval", "mixed", "ok")    # the issues that give the tables of a name different entities
WARNINGS = ("rules_ok", "mixed")    # issues that are shown, but are not conflicts: approved differently in some tables is a choice


def rules_say_phi(r, entity):
    """The entity of a column is not PHI, but the value rules propose free text or another entity:
    the check report on the client side BLOCKs it (see handoff.check)."""
    return (entity or "") in NOT_PHI_ENTITIES and (
        r["proposed"] == "free_text" or (r["status"] == "auto" and (r["proposed"] or "") not in NOT_PHI_ENTITIES
                                         and "value" in (r.get("source") or "")))


def issues(work_dir=WORK_DIR, rows=None):
    """{column name: [issue, ...]} for the review app: "related", "approval", "mixed", "ok" (the tables
    would get different entities), "rules" (not PHI, though the value rules say PHI) and "rules_ok"
    (the same, but approved as not PHI in every such table: no warning)."""
    rows = load(work_dir) if rows is None else rows
    out = defaultdict(list)
    for g in related_groups(work_dir, rows) or []:
        if g["conflict"]:
            for c in {k[3] for k in g["members"]}:
                if "related" not in out[c]:
                    out[c].append("related")
    stale, mixed, split = approval_issues(work_dir, rows)
    for c in sorted({c for _, c, _, _ in stale}):
        out[c].append("approval")
    for c in mixed:
        out[c].append("mixed")
    for c in split:
        out[c].append("ok")
    sources, approved, looked_at = _sources(work_dir), read_approved(work_dir), set()
    for r in rows:
        frozen = approved.get(_table_key(r), {}).get(r["column"])
        entity = frozen if frozen is not None else _settle(r, *sources)[0]
        if not rules_say_phi(r, entity):
            continue
        if frozen is not None:    # approved as not PHI: the client check only warns, it does not stop deid
            looked_at.add(r["column"])
        elif "rules" not in out[r["column"]]:
            out[r["column"]].append("rules")
    for c in looked_at:
        if "rules" not in out[c]:
            out[c].append("rules_ok")    # "rules" in every table it is in, but approved there: no warning, only for the filter
    return dict(out)


def conflicts(work_dir=WORK_DIR, show=20):
    """
    Print the groups of related columns whose entities differ (names and entities only, no values).
    Returns them; write  _ = review.conflicts()  in a notebook to keep the list from being printed.
    """
    found = related_groups(work_dir)
    if found is None:
        print("no relations: run explore.build() first (the explore page)")
        return []
    bad = [g for g in found if g["conflict"]]
    print(f"{len(found)} groups of related columns, {len(bad)} with different entities")
    for g in bad[:show]:
        seen = defaultdict(set)
        for k, e in g["entities"].items():
            seen[e if e is not None else "undecided"].add(k[3])
        print("  " + "  |  ".join(f"{e or 'none'}: {', '.join(sorted(c)[:4])}{' ...' if len(c) > 4 else ''}" for e, c in sorted(seen.items())))
    return bad


def build_map(work_dir=WORK_DIR, schema=None):
    """
    schema="MY_DB.MY_SCHEMA" writes the map of that schema only (the other map files stay as they are).
    Combine the automatic proposals with the decisions and write, per schema,
    <work_dir>/mapping/<DB>/<SCHEMA>/deid_map.json = {TABLE: {column: entity}}.
    "" means not PHI, "drop" means the column is removed. A table with an undecided
    column is left out. Where a gold map (evaluate.adopt) covers a column it is used as it
    is, unless you decided that column yourself. An approved column (approve()) keeps the
    entity it was approved with. A table with a column whose related columns (same key in
    other tables, see related_groups()) have another entity is left out as well, because the tables
    would no longer join; conflicts() lists them. Returns {(database, schema): {TABLE: {column: entity}}}.
    """
    decisions, by_model, gold = _sources(work_dir)
    approved = read_approved(work_dir)

    tables, undecided, from_gold, overruled, final, final_names = defaultdict(dict), Counter(), 0, 0, 0, set()
    asked, only = schema, schema and tuple(schema.upper().split(".", 1))    # "schema" is reused by the loops below
    for r in load(work_dir):
        key = (r["database"], r["schema"], r["table"])
        if only and (r["database"].upper(), r["schema"].upper()) != only:
            continue
        entity = approved.get(_table_key(r), {}).get(r["column"])
        if entity is not None:    # approved: frozen, whatever the other sources say now
            final += 1
            final_names.add(r["column"])
        else:
            entity, how = _settle(r, decisions, by_model, gold)
            overruled += gold_entity(r, gold) is None and gold.get(r["table"].upper(), {}).get(r["column"].upper()) == ""
            from_gold += how == "gold"
            if entity is None:
                undecided[key] += 1
                entity = r["proposed"]
        tables[key][r["column"]] = "masked" if entity == "drop" else entity    # columns are never dropped: masked keeps them

    found = related_groups(work_dir)
    clash = Counter()    # table -> its columns in a group of related columns with different entities
    for g in found or []:
        if g["conflict"]:
            for k in g["members"]:
                if k[:3] in tables:
                    clash[k[:3]] += 1
    maps = defaultdict(dict)
    for (db, schema, table), column_map in tables.items():
        if not undecided[db, schema, table] and not clash[db, schema, table]:
            maps[db, schema][table] = column_map
    for (db, schema), table_maps in maps.items():
        out = os.path.join(work_dir, "mapping", db, schema)
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "deid_map.json"), "w") as f:
            json.dump(table_maps, f, indent=4)

    ready = sum(len(m) for m in maps.values())
    if only and not tables:
        raise ValueError(f"no such schema: {asked} (write it as MY_DB.MY_SCHEMA)")
    print((f"{asked}: " if only else "") + f"tables: {ready} ready, {sum(1 for k in tables if undecided[k])} waiting for {sum(undecided.values())} column decisions"
          + (f"; {from_gold} columns taken from the gold maps" if from_gold else "")
          + (f"; {final} columns approved ({len(final_names)} column names: a name is counted once per table here)" if final else ""))
    if overruled:
        print(f"{overruled} columns: the gold map says not PHI but the values say otherwise (dates, names, free text); "
              "the gold map is not used for them")
    held = [k for k in clash if not undecided[k]]
    if held:
        print(f"{len(held)} tables held back: {sum(clash[k] for k in held)} of their columns have related columns with "
              "another entity, so the tables would not join after deid. See review.conflicts() or the Conflicts tab of the app")
    if found is None:
        print("related columns not checked: explore.build() has not run (the explore page)")
    print(f"-> {os.path.join(work_dir, 'mapping', *(only or ('<DB>', '<SCHEMA>')), 'deid_map.json')}")
    return dict(maps)
