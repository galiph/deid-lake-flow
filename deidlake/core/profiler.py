# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Column profiles computed inside Snowflake. Only aggregates come back; no table is downloaded.
Run discover() first: the tables and columns are read from its catalog.

Usage in a notebook:
    import sys; sys.path.insert(0, "<app>/deidlake/core")
    from profiler import profile

    profile(schemas=["MY_SCHEMA"])            # run / resume
    profile(schemas={"MY_SCHEMA": ["MY_TABLE"]})   # only these tables
    profile(tables=["MY_TABLE"], restart=True) # redo
    profile(databases=["MY_DB"], full_catalog=True)   # a database the last discover() did not cover

    background(schemas=...)    # the same, but the notebook stays free
    progress()                                        # last lines of <work_dir>/profile.log

Output: <work_dir>/profile/<DB>/<SCHEMA>/<TABLE>.parquet, one row per column.
        A table with a file is DONE (resume skips it).
The "top" column holds real values, so these files are PHI and must stay on this machine.

Per column: non-null count, approximate distinct count, most frequent values.
Text columns also get: length min/avg/max, values with a space, value shapes
("Aaaa 99") and how many values look like a date, email, phone, ... (DETECTORS).
"""

import json
import connection
import os
import re
import threading
import time

import pyarrow as pa
import pyarrow.parquet as pq

try:
    import snowflake.connector
except ImportError:    # only the Snowflake steps need it
    pass

from discover import WORK_DIR, selector

SAMPLE_ROWS = 1_000_000     # larger tables (and views, whose size is unknown) are sampled
TOP_N = 25                  # most frequent values kept per column
SHAPE_N = 10                # most frequent value shapes kept per text column
TRUNCATE = 200              # values are cut to this length before counting
COLS_PER_QUERY = 40         # wide tables are profiled in several queries
BLOCK_FROM = 20             # tables with more than BLOCK_FROM * SAMPLE_ROWS rows are sampled by block
BLOCK_ROWS = 5              # ... aiming at BLOCK_ROWS * SAMPLE_ROWS rows
COMPLEX_TYPES = ("VARIANT", "OBJECT", "ARRAY", "BINARY", "GEOGRAPHY", "GEOMETRY", "VECTOR")

# REGEXP_LIKE must match the whole value; $$...$$ strings need no backslash escaping
DETECTORS = {
    "date": r"\d{4}-\d{2}-\d{2}",
    "timestamp": r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?",
    "time": r"\d{2}:\d{2}(:\d{2})?",
    "email": r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}",
    "phone": r"(\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}",
    "ssn": r"\d{3}-\d{2}-\d{4}",
    "zip": r"\d{5}(-\d{4})?",
    "number": r"-?\d+(\.\d+)?",
}
_UPPER, _LOWER, _DIGIT = "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz", "0123456789"
_SHAPE = f"'{_UPPER}{_LOWER}{_DIGIT}', '{'A' * 26}{'a' * 26}{'9' * 10}'"    # letters -> A/a, digits -> 9

INT_STATS = ["non_null", "distinct", "len_min", "len_max", "n_space", "n_rtf"] + [f"n_{d}" for d in DETECTORS]
PROFILE_SCHEMA = pa.schema(
    [(n, pa.string()) for n in ("database", "schema", "table", "column", "data_type")]
    + [("position", pa.int32()), ("scanned", pa.int64()), ("sampled", pa.bool_())]
    + [(n, pa.int64()) for n in INT_STATS]
    + [("len_avg", pa.float64()), ("top", pa.string()), ("shapes", pa.string())])    # top / shapes: JSON [[value, count], ...]


def _q(name):
    return '"' + name.replace('"', '""') + '"'


# As of: every read of a table (profile, tail, longest, try, deid, verify) sees the table as it was at one moment,
# with Snowflake Time Travel. Set on the tables page; kept on this machine, next to the code (like shift.json).
AS_OF_FILE = os.path.join(os.environ.get("DEID_LAKE_HOME") or os.path.dirname(os.path.abspath(__file__)), "as_of.json")
AS_OF_FORMAT = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")    # UTC
_VIEWS = {}


def as_of():
    """The moment the tables are read at, "YYYY-MM-DD HH:MM:SS" in UTC, or "" (now)."""
    try:
        with open(AS_OF_FILE) as f:
            at = (json.load(f) or {}).get("at") or ""
    except (OSError, ValueError):
        return ""
    return at if AS_OF_FORMAT.match(at) else ""


def set_as_of(at):
    """Save the as-of moment ("" = read the tables as they are now). Returns it."""
    at = (at or "").strip().replace("T", " ")
    if len(at) == 10:
        at += " 00:00:00"
    elif len(at) == 16:
        at += ":00"
    if at and not AS_OF_FORMAT.match(at):
        raise ValueError("as of: write YYYY-MM-DD HH:MM:SS (UTC), or leave it empty for now")
    with open(AS_OF_FILE, "w") as f:
        json.dump({"at": at, "set": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
    return at


def is_view(db, schema, table, work_dir=WORK_DIR):
    """True when the catalog says this is a view: views have no Time Travel and are read as they are now."""
    path = os.path.join(work_dir, "catalog", "tables.parquet")
    try:
        stamp = (path, os.path.getmtime(path))
    except OSError:
        return False
    if stamp not in _VIEWS:
        _VIEWS.clear()
        _VIEWS[stamp] = {(t["database"], t["schema"], t["table"]) for t in pq.read_table(
            path, columns=["database", "schema", "table", "table_type"]).to_pylist() if t["table_type"] == "VIEW"}
    return (db, schema, table) in _VIEWS[stamp]


def table_sql(db, schema, table, work_dir=WORK_DIR, at=None):
    """The table in a FROM clause: "DB"."SCHEMA"."TABLE", with AT(TIMESTAMP => ...) when an as-of moment is set
    (not for views). A SAMPLE clause goes after it."""
    name = f"{_q(db)}.{_q(schema)}.{_q(table)}"
    at = as_of() if at is None else at
    if not at or is_view(db, schema, table, work_dir):
        return name
    return f"{name} AT(TIMESTAMP => TO_TIMESTAMP_TZ('{at} +00:00', 'YYYY-MM-DD HH24:MI:SS TZH:TZM'))"


def sample_clause(rows, sample_rows=SAMPLE_ROWS, block=True):
    """
    The SAMPLE part of a query for a table with this many rows (None = unknown, a view).
    A row sample has to read the whole table. For very large tables that is slow and costly,
    so they are sampled by block: only a few storage blocks are read. A block sample is less
    random (rows that were loaded together come together), which is fine for a profile.
    """
    if rows is not None and rows <= sample_rows:
        return ""
    if block and rows is not None and rows > BLOCK_FROM * sample_rows:
        return f" SAMPLE SYSTEM ({100 * BLOCK_ROWS * sample_rows / rows:.6f})"
    return f" SAMPLE ({sample_rows} ROWS)"


def build_query(db, schema, table, cols, sample="", top_n=TOP_N):
    """
    One aggregate query for some columns of a table.
      cols : [(column, data_type)]
    Returns (sql, keys): result position 0 is the number of rows scanned,
    position i + 1 is the statistic keys[i] = (column, stat).
    """
    exprs, keys = ["COUNT(*)"], []

    def add(col, stat, expr):
        exprs.append(expr)
        keys.append((col, stat))

    for name, dtype in cols:
        c = _q(name)
        add(name, "non_null", f"COUNT({c})")
        if dtype in COMPLEX_TYPES:
            continue
        add(name, "distinct", f"APPROX_COUNT_DISTINCT({c})")
        add(name, "top", f"APPROX_TOP_K(HEX_ENCODE(LEFT({c}::VARCHAR, {TRUNCATE})), {top_n}, 1000)")
        if dtype != "TEXT":
            continue
        add(name, "len_min", f"MIN(LEN({c}))")
        add(name, "len_max", f"MAX(LEN({c}))")
        add(name, "len_avg", f"AVG(LEN({c}))")
        add(name, "n_space", f"COUNT_IF(CONTAINS({c}, ' '))")
        add(name, "n_rtf", f"COUNT_IF(STARTSWITH({c}, $${{\\rtf$$))")
        add(name, "shapes", f"APPROX_TOP_K(HEX_ENCODE(TRANSLATE(LEFT({c}, 40), {_SHAPE})), {SHAPE_N}, 1000)")
        for det, pattern in DETECTORS.items():
            add(name, f"n_{det}", f"COUNT_IF(REGEXP_LIKE({c}, $${pattern}$$))")

    return f"SELECT {', '.join(exprs)}\nFROM {table_sql(db, schema, table)}{sample}", keys


def unhex(value):
    """
    Values come back hex encoded, because a table can hold bytes that are not valid text
    and the Snowflake client then fails on the whole result. Bad bytes become "\ufffd".
    """
    return None if value is None else bytes.fromhex(value).decode("utf-8", errors="replace")


def _query(cur, t, chunk, sample, top_n, errors):
    """
    Statistics of some columns: (rows scanned, {column: {stat: value}}).
    If the query fails it is split in two and tried again, down to single columns, so one
    heavy column does not lose the whole table. A column that fails alone gets no statistics.
    """
    try:
        sql, keys = build_query(t["database"], t["schema"], t["table"],
                                [(c["column"], c["data_type"]) for c in chunk], sample, top_n)
        row = cur.execute(sql).fetchone()
    except Exception as e:
        errors.append(str(e)[:200])
        if len(chunk) == 1:
            return None, {chunk[0]["column"]: {"failed": True}}
        half = len(chunk) // 2
        (n1, s1), (n2, s2) = (_query(cur, t, part, sample, top_n, errors) for part in (chunk[:half], chunk[half:]))
        return (n1 if n1 is not None else n2), {**s1, **s2}
    stats = {c["column"]: {} for c in chunk}
    for (col, stat), v in zip(keys, row[1:]):
        if v is not None and stat in ("top", "shapes"):
            v = json.dumps([[unhex(value), n] for value, n in json.loads(v)])
        elif v is not None:
            v = float(v) if stat == "len_avg" else int(v)
        stats[col][stat] = v
    return int(row[0]), stats


def profile_table(cur, t, cols, sample_rows=SAMPLE_ROWS, top_n=TOP_N, cols_per_query=COLS_PER_QUERY):
    """
    Profile one table; returns one dict per column.
      t    : catalog row of the table (database, schema, table, rows)
      cols : catalog rows of its columns, in table order
    A column whose query failed has non_null = None (classify sends it to review).
    """
    sample, out, errors, lost = sample_clause(t["rows"], sample_rows), [], [], 0
    for i in range(0, len(cols), cols_per_query):
        chunk = cols[i:i + cols_per_query]
        scanned, stats = _query(cur, t, chunk, sample, top_n, errors)
        if "SYSTEM" in sample and scanned is not None and scanned < sample_rows / 10:
            # unlucky blocks, too few rows to trust: use a row sample
            return profile_table(cur, dict(t, rows=None), cols, sample_rows, top_n, cols_per_query)
        for c in chunk:
            s = stats[c["column"]]
            failed = s.pop("failed", False)
            lost += failed
            out.append({"database": t["database"], "schema": t["schema"], "table": t["table"],
                        "column": c["column"], "data_type": c["data_type"], "position": c["position"],
                        "scanned": scanned or 0, "sampled": bool(sample), **({"non_null": None} if failed else s)})
    if lost == len(cols):
        raise RuntimeError(errors[-1])
    return out


def _profiled_columns(path):
    """The column names of a profile file, or None when there is none (or it cannot be read)."""
    try:
        return set(pq.read_table(path, columns=["column"]).column("column").to_pylist())
    except Exception:
        return None


def profile_path(work_dir, t):
    safe = lambda s: re.sub(r"[^A-Za-z0-9_.$-]", "_", s)
    return os.path.join(work_dir, "profile", safe(t["database"]), safe(t["schema"]), safe(t["table"]) + ".parquet")


@connection.old_call
def profile(databases=None, schemas=None, tables=None, work_dir=WORK_DIR,
            sample_rows=SAMPLE_ROWS, restart=False, full_catalog=False, say=print):
    """
    Profile every table of the catalog that matches the filters; resumes where it stopped.
      databases / schemas / tables : None = all; or lists of names to keep.
                    schemas can also be {schema: [tables]}, as in discover()
      sample_rows : tables with more rows than this are sampled (statistics are then estimates)
      restart     : profile again even if a result file exists
      full_catalog: take the tables from the full catalog of explore.collect() (every database)
                    instead of the catalog of the last discover(); give databases= or schemas= with it
      say         : where the progress lines go (background() sends them to a file)
    Smallest tables run first. A failure in one table does not stop the others.
    Returns {"db.schema.table": "ok" | "skipped: ..." | "failed: ..."}.
    """
    cat = os.path.join(work_dir, "explore", "catalog") if full_catalog else os.path.join(work_dir, "catalog")
    if full_catalog and not (databases or schemas or tables):
        raise ValueError("full_catalog=True needs databases=, schemas= or tables=: every database at once is too much")
    if not os.path.exists(os.path.join(cat, "tables.parquet")):
        raise FileNotFoundError(f"no catalog in {cat}: run " + ("explore.collect()" if full_catalog else "discover()") + " first")
    todo = pq.read_table(os.path.join(cat, "tables.parquet")).to_pylist()
    keep = selector(schemas)
    todo = [t for t in todo if keep(t["schema"], t["table"], t["database"])]
    for key, names in (("database", databases), ("table", tables)):
        if names:
            todo = [t for t in todo if t[key] in set(names)]
    todo.sort(key=lambda t: t["bytes"] or 0)

    by_table = {}
    for c in pq.read_table(os.path.join(cat, "columns.parquet")).to_pylist():
        by_table.setdefault((c["database"], c["schema"], c["table"]), []).append(c)

    results = {}
    with connection.connect() as conn, conn.cursor() as cur:
        for i, t in enumerate(todo, 1):
            name = f"{t['database']}.{t['schema']}.{t['table']}"
            path = profile_path(work_dir, t)
            cols = sorted(by_table.get((t["database"], t["schema"], t["table"]), []),
                          key=lambda c: c["position"])
            if os.path.exists(path) and not restart:
                results[name] = "skipped: already done"
            elif t["rows"] == 0 or not cols:
                results[name] = "skipped: empty"
            else:
                start = time.time()
                try:
                    rows = profile_table(cur, t, cols, sample_rows)
                    before = _profiled_columns(path)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    pq.write_table(pa.Table.from_pylist(rows, schema=PROFILE_SCHEMA), path + ".tmp")
                    os.replace(path + ".tmp", path)    # a crash never leaves a half-written "done" file
                    results[name] = "ok"
                    if before is not None:    # columns new in the table or gone from it: an old approval must not carry over
                        import review
                        now = {r["column"] for r in rows}
                        reset = review.forget_approvals(name, (now - before) | (before - now), work_dir)
                        if reset:
                            say(f"    {len(reset)} approvals removed, the columns are new in the table or gone from it "
                                f"since the last profile (approve them again): {reset[:10]}")
                    lost = sum(r.get("non_null") is None for r in rows)
                    note = (f"{len(cols)} cols, {max(r['scanned'] for r in rows):,} rows" + (" (sample)" if rows[0]["sampled"] else "")
                            + (f", {lost} columns could not be profiled" if lost else ""))
                except Exception as e:
                    results[name] = f"failed: {str(e)[:200]}"
                    note = results[name]
                say(f"[{i}/{len(todo)}] {name}: {note}  {time.time() - start:.0f}s")

    counts = {}
    for r in results.values():
        counts[r.split(":")[0]] = counts.get(r.split(":")[0], 0) + 1
    say(f"SUMMARY: {counts}  ->  {os.path.join(work_dir, 'profile')}")
    return results


def spawn(func, log_path, *args, **options):
    """
    Run func(*args, say=..., **options) in a background thread of the notebook. Its progress
    lines go to the file log_path, each with the time in front. Returns the thread.
    """
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    log = open(log_path, "a", buffering=1)
    say = lambda line: log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {line}\n")

    def run():
        say("START")
        try:
            func(*args, say=say, **options)
        except Exception as e:
            say(f"STOPPED: {str(e)[:300]}")

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    print(f"running in the background; progress goes to {log_path}")
    return thread


def tail(log_path, n=15):
    """Print the last lines of a background log."""
    with open(log_path) as f:
        print("".join(f.readlines()[-n:]), end="")


@connection.old_call
def background(**options):
    """
    Run profile() in the background, so the notebook stays free. Takes the same options.
    Progress goes to <work_dir>/profile.log (table names and timings, no values); read it
    with progress(). It stops when the kernel restarts; run it again and it resumes.
    """
    return spawn(profile, os.path.join(options.get("work_dir", WORK_DIR), "profile.log"), **options)


def progress(work_dir=WORK_DIR, n=15):
    """Print the last lines of the background log."""
    tail(os.path.join(work_dir, "profile.log"), n)
