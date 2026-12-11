# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Discovery: which databases, schemas, tables and columns exist in Snowflake.
Reads metadata only (INFORMATION_SCHEMA); no table data is touched.

Usage in a notebook:
    import sys; sys.path.insert(0, "<app>/deidlake/core")
    from discover import discover

    tables, columns = discover()                       # everything visible
    tables, columns = discover(databases=["MY_DB"])  # only these
    wanted = {"MY_SCHEMA": ["MY_TABLE", "MY_PREFIX_*"],                      # only these tables (* = wildcard)
              "MY_DB.MY_OTHER_SCHEMA": []}                                   # a schema of one database only
    tables, columns = discover(databases=["MY_DB"], schemas=wanted)
The same schemas=... value works in profile() and classify().

Output: <work_dir>/catalog/tables.parquet   one row per table / view
        <work_dir>/catalog/columns.parquet  one row per column, with the real Snowflake type
"""

import connection
import os
import time
from collections import defaultdict
from fnmatch import fnmatchcase

import pyarrow as pa
import pyarrow.parquet as pq
try:
    import snowflake.connector
except ImportError:    # only the Snowflake steps need it
    pass

# DEID_LAKE_HOME (set by client.py): a separate root for the client side, so that it never writes
# into our work folder, lake, date shift or DuckDB file on the same machine
ROOT = os.environ.get("DEID_LAKE_HOME") or ""
WORK_DIR = os.environ.get("DEID_LAKE_WORK") or (os.path.join(ROOT, "work") if ROOT else os.path.expanduser("~/deid_lake/work"))
OUT_ROOT = os.environ.get("DEID_LAKE_OUT") or os.path.join(ROOT or os.path.expanduser("~/deid_lake"), "lake")    # deid output root, see deid_path()
SKIP_DATABASES = ("SNOWFLAKE", "SNOWFLAKE_SAMPLE_DATA")    # Snowflake's own databases

TABLE_SQL = """SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, ROW_COUNT, BYTES
               FROM "{db}".INFORMATION_SCHEMA.TABLES
               WHERE TABLE_SCHEMA <> 'INFORMATION_SCHEMA'"""
# asked per schema: one query for a whole database can fail with "too much data"
COLUMN_SQL = """SELECT TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION, DATA_TYPE,
                       CHARACTER_MAXIMUM_LENGTH, COMMENT
                FROM "{db}".INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %s"""

TABLE_SCHEMA = pa.schema([("database", pa.string()), ("schema", pa.string()),
                          ("table", pa.string()), ("table_type", pa.string()),
                          ("rows", pa.int64()), ("bytes", pa.int64()),
                          ("simple_name", pa.bool_()), ("deid_done", pa.bool_())])
COLUMN_SCHEMA = pa.schema([("database", pa.string()), ("schema", pa.string()),
                           ("table", pa.string()), ("column", pa.string()),
                           ("position", pa.int32()), ("data_type", pa.string()),
                           ("max_length", pa.int64()), ("comment", pa.string())])


def deid_path(schema, table):
    """Where the deidentified copy of a table is written."""
    return os.path.join(OUT_ROOT, schema, "data", "deid_tables", f"{table}.parquet")


def _simple(name):
    """True if the name works unquoted in SQL (upper case letters, digits, _ and $)."""
    return name == name.upper() and name.replace("_", "").replace("$", "").isalnum()


def selector(schemas):
    """
    Turn the schemas filter into keep(schema, table, database=None) -> bool. schemas is None
    (everything), a list of schema names, or {schema: [tables]} (an empty list = every table).
    A schema can be written as "MY_DB.MY_SCHEMA" to take it from that database only (needed
    when two databases have a schema of the same name). A table can hold * as a wildcard.
    """
    if not schemas:
        return lambda schema, table, database=None: True
    if not isinstance(schemas, dict):
        schemas = {s: () for s in schemas}
    want = defaultdict(list)    # schema -> [(database or None, table patterns)]
    for key, ts in schemas.items():
        db, _, schema = key.upper().rpartition(".")
        want[schema].append((db or None, [t.upper() for t in ts or ()]))

    def keep(schema, table, database=None):
        for db, patterns in want.get(schema.upper(), ()):
            if db and database and db != database.upper():
                continue
            if not patterns or any(fnmatchcase(table.upper(), p) for p in patterns):
                return True
        return False
    return keep


def _int(v):
    return None if v is None else int(v)


@connection.old_call
def discover(databases=None, schemas=None, work_dir=WORK_DIR):
    """
    Build the catalog and print one summary line per schema.
      databases : None = every database the role can see (except Snowflake's own)
      schemas   : None = all; a list of schema names; or {schema: [tables]} to keep only those tables
    Returns (tables, columns) as lists of dicts; the same rows are written as Parquet.
    """
    keep = selector(schemas)
    tables, columns, errors = [], [], {}

    with connection.connect() as conn, conn.cursor() as cur:
        if databases is None:
            cur.execute("SHOW DATABASES")
            name_idx = [d[0] for d in cur.description].index("name")
            databases = [r[name_idx] for r in cur.fetchall() if r[name_idx] not in SKIP_DATABASES]

        print(f"{len(databases)} databases to scan")
        for i, db in enumerate(databases, 1):
            start, n_before = time.time(), len(columns)
            try:
                rows = [r for r in cur.execute(TABLE_SQL.format(db=db)).fetchall()
                        if keep(r[0], r[1], db)]
                for schema, table, kind, n_rows, n_bytes in rows:
                    tables.append({"database": db, "schema": schema, "table": table,
                                   "table_type": kind, "rows": _int(n_rows), "bytes": _int(n_bytes),
                                   "simple_name": _simple(table),
                                   "deid_done": os.path.isdir(deid_path(schema, table))})
                for schema in sorted({r[0] for r in rows}):
                    for t, c, pos, dtype, max_len, comment in cur.execute(
                            COLUMN_SQL.format(db=db), (schema,)).fetchall():
                        if not keep(schema, t, db):
                            continue
                        columns.append({"database": db, "schema": schema, "table": t, "column": c,
                                        "position": _int(pos), "data_type": dtype,
                                        "max_length": _int(max_len), "comment": comment})
            except Exception as e:    # no access to one database must not stop the others
                errors[db] = str(e)[:200]
            print(f"  [{i}/{len(databases)}] {db}: {len(columns) - n_before} columns  {time.time() - start:.0f}s"
                  + ("  FAILED" if db in errors else ""), flush=True)

    out = os.path.join(work_dir, "catalog")
    os.makedirs(out, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(tables, schema=TABLE_SCHEMA), os.path.join(out, "tables.parquet"))
    pq.write_table(pa.Table.from_pylist(columns, schema=COLUMN_SCHEMA), os.path.join(out, "columns.parquet"))

    _summary(tables, columns, errors)
    if isinstance(schemas, dict):    # asked for by name: say which ones do not exist
        asked = [(key, t) for key, ts in schemas.items() for t in ts or ()]
        missing = [f"{key}.{t}" for key, t in asked
                   if not any(selector({key: [t]})(x["schema"], x["table"], x["database"]) for x in tables)]
        print(f"asked for {len(asked)} tables, {len(missing)} not found" + (": " + ", ".join(missing) if missing else ""))
    print(f"\ncatalog -> {out}")
    return tables, columns


def _summary(tables, columns, errors):
    n_cols = defaultdict(int)
    for c in columns:
        n_cols[c["database"], c["schema"]] += 1
    groups = defaultdict(list)
    for t in tables:
        groups[t["database"], t["schema"]].append(t)

    print(f"{'database.schema':<50} {'tables':>7} {'views':>6} {'columns':>8} {'rows':>16} {'GB':>9} {'deid':>5}")
    for (db, schema), ts in sorted(groups.items(), key=lambda g: -sum(t["bytes"] or 0 for t in g[1])):
        views = sum(t["table_type"] == "VIEW" for t in ts)
        print(f"{db + '.' + schema:<50} {len(ts) - views:>7} {views:>6} {n_cols[db, schema]:>8} "
              f"{sum(t['rows'] or 0 for t in ts):>16,} {sum(t['bytes'] or 0 for t in ts) / 1024 ** 3:>9,.1f} "
              f"{sum(t['deid_done'] for t in ts):>5}")
    print(f"TOTAL: {len(groups)} schemas, {len(tables)} tables/views, {len(columns)} columns")

    # the deid output path has no database part, so the same schema name twice would collide
    by_schema = defaultdict(set)
    for db, schema in groups:
        by_schema[schema].add(db)
    for schema, dbs in by_schema.items():
        if len(dbs) > 1:
            print(f"WARNING: schema {schema} exists in {sorted(dbs)} - deid output folders would collide; "
                  f'to take both, give one its own folder: deid(folders={{"<database>.{schema}": "MY_FOLDER"}}); '
                  f'to take one, write it as "<database>.{schema}" in schemas')
    odd = [t for t in tables if not t["simple_name"]]
    if odd:
        print(f"WARNING: {len(odd)} table names need quoting in SQL (simple_name = false in the catalog)")
    for db, err in errors.items():
        print(f"FAILED {db}: {err}")
