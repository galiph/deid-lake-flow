# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Snowflake -> local Parquet for one table (used by deid.py; the raw copy is temporary).

Steps:
  1. COPY INTO a private folder of the user stage (@~/deid_lake/<DB>/<SCHEMA>/<TABLE>/) as Parquet.
     Date / timestamp columns are written as text, so very old dates are kept exactly
     and Spark has no calendar problems.
  2. GET the files, with retries; a retry downloads only the files that are still missing.
  3. Check that the local row count equals the rows Snowflake unloaded.
  4. REMOVE the files from the stage.
Only the columns in "keep" are unloaded, so dropped columns never reach this machine.
"""

import os
import shutil
from pathlib import Path

import pyarrow.parquet as pq

from profiler import _q, table_sql

TS_FMT = "YYYY-MM-DD HH24:MI:SS"    # timestamps as text; TIMESTAMP_TZ / LTZ are converted to UTC first
MAX_FILE_SIZE = 16_000_000          # about 16 MB per Parquet file: Spark works on one file at a time, small files show progress
PARALLEL = 32                       # parallel downloads; halves on each retry
RETRIES = 3
FILES_PER_GET = 200                 # missing files asked for per GET on a retry


def live_columns(cur, db, schema, table):
    """[(column, data_type)] as the table is now, in table order."""
    rows = cur.execute(f"""SELECT COLUMN_NAME, DATA_TYPE FROM {_q(db)}.INFORMATION_SCHEMA.COLUMNS
                           WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION""",
                       (schema, table)).fetchall()
    if not rows:
        raise RuntimeError("no columns found (wrong name or no access?)")
    return [(r[0], r[1]) for r in rows]


def build_select(db, schema, table, columns, limit=None, sample=False):
    """SELECT with dates and timestamps as text. columns = [(column, data_type)] to unload.
    limit: the first rows only; with sample=True: that many rows taken at random from the whole table."""
    exprs = []
    for name, dtype in columns:
        q = _q(name)
        if dtype in ("TIMESTAMP_TZ", "TIMESTAMP_LTZ"):
            exprs.append(f"TO_VARCHAR(CONVERT_TIMEZONE('UTC', {q})::TIMESTAMP_NTZ, '{TS_FMT}') AS {q}")
        elif dtype == "TIMESTAMP_NTZ":
            exprs.append(f"TO_VARCHAR({q}, '{TS_FMT}') AS {q}")
        elif dtype == "DATE":
            exprs.append(f"TO_VARCHAR({q}, 'YYYY-MM-DD') AS {q}")
        elif dtype == "TIME":
            exprs.append(f"TO_VARCHAR({q}, 'HH24:MI:SS') AS {q}")
        elif dtype in ("VARIANT", "OBJECT", "ARRAY"):
            exprs.append(f"TO_JSON({q}) AS {q}")
        else:
            exprs.append(q)
    return (f"SELECT {', '.join(exprs)} FROM {table_sql(db, schema, table)}"
            + ((f" SAMPLE ({int(limit)} ROWS)" if sample else f" LIMIT {int(limit)}") if limit else ""))


def _parquet_files(folder):
    return {f for f in os.listdir(folder) if f.endswith(".parquet")}


def row_count(folder):
    """Rows in a local Parquet folder (metadata only)."""
    return sum(pq.ParquetFile(os.path.join(root, f)).metadata.num_rows
               for root, _, names in os.walk(folder) for f in names if f.endswith(".parquet"))


def _download(cur, stage, out, say):
    target, parallel = Path(out).as_uri() + "/", PARALLEL
    on_stage = {os.path.basename(r[0]) for r in cur.execute(f"LIST {stage}").fetchall()}
    missing = sorted(on_stage)
    for attempt in range(1, RETRIES + 1):
        try:
            if len(missing) == len(on_stage):
                cur.execute(f"GET {stage} '{target}' PARALLEL = {parallel}")
            else:    # only the missing files; '[.]' avoids backslashes in the SQL text
                for i in range(0, len(missing), FILES_PER_GET):
                    pattern = ".*(" + "|".join(f.replace(".", "[.]") for f in missing[i:i + FILES_PER_GET]) + ")$"
                    cur.execute(f"GET {stage} '{target}' PARALLEL = {parallel} PATTERN = '{pattern}'")
        except Exception as e:
            say(f"    download attempt {attempt} error: {str(e)[:200]}")
        for f in os.listdir(out):    # broken partial downloads
            if f.endswith(".part"):
                os.remove(os.path.join(out, f))
        missing = sorted(on_stage - _parquet_files(out))
        if not missing:
            return
        parallel = max(4, parallel // 2)
    raise RuntimeError(f"{len(missing)} of {len(on_stage)} files still missing after {RETRIES} attempts")


def unload(cur, db, schema, table, out, columns, limit=None, say=print, sample=False):
    """
    Unload the given columns of one table into the folder "out" (emptied first).
    Returns the number of rows. The stage folder is removed again, also after a failure.
    """
    for name in (db, schema, table):
        if not name.replace("_", "").replace("$", "").isalnum():
            raise RuntimeError(f"name {name!r} cannot be used in a stage path")
    stage = f"@~/deid_lake/{db}/{schema}/{table}{'__preview' if limit else ''}/"
    out = os.path.abspath(out)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    cur.execute(f"REMOVE {stage}")    # leftovers of an earlier run
    try:
        result = cur.execute(f"""COPY INTO {stage} FROM ({build_select(db, schema, table, columns, limit, sample)})
                                 FILE_FORMAT = (TYPE = PARQUET) HEADER = TRUE
                                 MAX_FILE_SIZE = {MAX_FILE_SIZE} OVERWRITE = TRUE""").fetchone()
        rows = int(result[0]) if result else 0
        if rows:
            _download(cur, stage, out, say)
            local = row_count(out)
            if local != rows:
                raise RuntimeError(f"row count mismatch: Snowflake unloaded {rows:,}, downloaded {local:,}")
        return rows
    finally:
        cur.execute(f"REMOVE {stage}")
