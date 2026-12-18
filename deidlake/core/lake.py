# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
The lake: the deidentified tables, made queryable with Spark SQL.

Usage in a notebook:
    from lake import register, start_spark
    spark = start_spark("/path/to/license.json")      # or your own way of starting the session
    register(spark)
    spark.sql("SELECT COUNT(*) FROM MY_SCHEMA.MY_TABLE").show()
    spark.sql("SELECT * FROM deid_status").show()      # what was deidentified, and when

Every finished table becomes <SCHEMA>.<TABLE> in the Spark catalog; the data stays where
deid.py wrote it. The catalog lives in the Spark session, so run register() in each new session.

Without Spark, at any time: duckdb_file() writes ~/deid_lake/lake.duckdb, one small file in which
every finished table is a view <SCHEMA>.<TABLE> on the same Parquet files (nothing is copied).
Open it with any DuckDB tool: a VS Code extension, DBeaver, or in a terminal
    duckdb -readonly ~/deid_lake/lake.duckdb
register() and deid() bring the file up to date by themselves (needs: pip install duckdb).

Tables that were deidentified earlier, outside this tool, are taken in with adopt():
    adopt("/path/to/the/old/folder", "MY_SCHEMA")
    adopt_background("/path/to/the/old/folder", "MY_SCHEMA"); adopt_progress()    # the notebook stays free

The official DuckDB UI on the same tables, kept running in a terminal (see ui()):
    nohup python ~/deid_lake/lake.py > ~/deid_lake/ui.log 2>&1 &
"""

import glob
import json
import os
import shutil
import sys
import time
from collections import Counter

import pyarrow.parquet as pq

from discover import WORK_DIR, deid_path

_HOME = os.environ.get("DEID_LAKE_HOME") or os.path.dirname(os.path.abspath(__file__))    # see discover.ROOT
DUCK_FILE = os.path.join(_HOME, "lake.duckdb")
UI_FILE = os.path.join(_HOME, "lake_ui.duckdb")    # the UI's own database, see ui()


def start_spark(license_file, memory=None, **conf):
    """
    Start the Spark NLP for Healthcare session, or return the one that is already running.
      license_file : the John Snow Labs license JSON (it holds SECRET and the license keys)
      memory       : driver memory such as "64G"; None = half of this machine's memory
                     (the other half is left for the language model and the system)
      conf         : more Spark settings, as {"spark.some.setting": "value"}
    """
    from pyspark.sql import SparkSession

    active = SparkSession.getActiveSession()
    if active:
        print("using the Spark session that is already running")
        return active
    import sparknlp_jsl

    # the Python workers must be this same Python: else Spark starts the "python3" of the PATH, often another
    # version without pyspark or too new for it ("No module named 'typing.io'"), and every task fails
    os.environ["PYSPARK_PYTHON"] = os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    # ... and they must find these modules (deid's date and age functions run in them): this folder on their path
    here = os.path.dirname(os.path.abspath(__file__))
    paths = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    if here not in paths:
        os.environ["PYTHONPATH"] = os.pathsep.join([here] + paths)
    with open(os.path.expanduser(license_file)) as f:
        keys = json.load(f)
    os.environ.update({k: str(v) for k, v in keys.items()})    # the libraries read the license from here
    if memory is None:
        memory = f"{max(4, os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') // 2 ** 31)}G"
    settings = {"spark.driver.memory": memory, "spark.driver.maxResultSize": "4G",
                "spark.serializer": "org.apache.spark.serializer.KryoSerializer",
                "spark.kryoserializer.buffer.max": "2000M"}
    settings["spark.executorEnv.PYTHONPATH"] = os.environ["PYTHONPATH"]
    settings.update(conf)
    spark = sparknlp_jsl.start(keys["SECRET"], params=settings)
    print(f"Spark {spark.version}, Spark NLP for Healthcare {sparknlp_jsl.version()}, driver memory {memory}, "
          f"{spark.conf.get('spark.ma' 'ster')} ({spark.sparkContext.defaultParallelism} tasks at a time)")
    return spark


def status(work_dir=WORK_DIR):
    """One dict per deidentified table (from the JSON files deid.py writes)."""
    out = []
    for path in sorted(glob.glob(os.path.join(work_dir, "deid", "*", "*", "*.json"))):
        try:
            with open(path) as f:
                out.append(json.load(f))
        except ValueError:    # being written at this moment: it is there on the next look
            pass
    return out


def write_status(path, record):
    """Write the JSON of a finished table in one step, so that nobody reads half of it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(record, f, indent=1)
    os.replace(path + ".tmp", path)


def register(spark, work_dir=WORK_DIR):
    """Register every finished table that is still on disk; returns how many."""
    tick = lambda name: "`" + name.replace("`", "``") + "`"
    done = [s for s in status(work_dir) if os.path.isdir(s["path"])]
    for s in done:    # the name in the lake: the output folder, which is the schema unless deid(folders=...) changed it
        s["lake_schema"] = s.get("lake_schema") or s["schema"]
    for schema in sorted({s["lake_schema"] for s in done}):
        spark.sql(f"CREATE DATABASE IF NOT EXISTS {tick(schema)}")
    for s in done:
        name = f"{tick(s['lake_schema'])}.{tick(s['table'])}"
        location = s["path"].replace("'", "\\'")
        # files in plain subfolders (a table written in parts) are only found when Spark is told to look there;
        # subfolders like year=2020 are partitions, which Spark finds by itself
        subfolders = [d for d in os.listdir(s["path"]) if os.path.isdir(os.path.join(s["path"], d)) and not d.startswith(("_", "."))]
        deep = "OPTIONS (recursiveFileLookup 'true') " if subfolders and not any("=" in d for d in subfolders) else ""
        spark.sql(f"CREATE TABLE IF NOT EXISTS {name} USING parquet {deep}LOCATION '{location}'")
        spark.sql(f"REFRESH TABLE {name}")
    if done:
        rows = [(s["database"], s["schema"], s["lake_schema"], s["table"], s["rows"], s["columns"], len(s["dropped"]),
                 s["deidentified"], sum(s["dates_set_to_null"].values()), s["finished"], s["path"],
                 s.get("source", "deid_lake")) for s in done]
        spark.createDataFrame(rows, "database string, schema string, lake_schema string, table string, rows long, columns int, "
                                    "dropped int, deidentified int, dates_set_to_null long, finished string, "
                                    "path string, source string").createOrReplaceTempView("deid_status")
    print(f"{len(done)} tables registered" + (" (see the view deid_status)" if done else ""))
    duckdb_file(work_dir=work_dir)
    return len(done)


def _rows(path):
    """Rows of a Parquet file or folder (metadata only)."""
    files = [path] if os.path.isfile(path) else [os.path.join(root, f) for root, _, names in os.walk(path)
                                                 for f in names if f.endswith(".parquet")]
    return sum(pq.ParquetFile(f).metadata.num_rows for f in files), files


def adopt(source, schema, database=None, tables=None, replace=False, work_dir=WORK_DIR, say=print):
    """
    Take tables that were deidentified earlier, outside this tool, into the lake.
      source   : a folder with one <TABLE>.parquet per table (a Spark output folder or a single file)
      schema   : the schema they belong to; they go to .../schemas/<schema>/data/deid_tables/
      database : only needed when the catalog does not know the table (or knows it in two databases)
      tables   : only these table names (default: all in the folder)
      replace  : overwrite a table that is already in the lake with other rows
    A table is copied (not moved; nothing is copied when it already is in its place), its row
    count is checked, and it is marked as finished: register(), the DuckDB file and the UI show
    it, and deid() does not process it again. The data itself is not checked or changed: it is
    as deidentified as the earlier run made it.
    """
    known = {}
    catalog = os.path.join(work_dir, "catalog", "tables.parquet")
    if os.path.exists(catalog):
        for t in pq.read_table(catalog).to_pylist():
            known.setdefault((t["schema"].upper(), t["table"].upper()), set()).add(t["database"])
    names = sorted(n for n in os.listdir(source) if n.endswith(".parquet") and not n.startswith((".", "_")))
    if tables:
        names = [n for n in names if n[:-len(".parquet")].upper() in {x.upper() for x in tables}]
    say(f"{len(names)} tables in {source}")
    counts = Counter()
    for i, n in enumerate(names, 1):
        table, src, dest = n[:-len(".parquet")], os.path.join(source, n), deid_path(schema, n[:-len(".parquet")])
        try:
            dbs = {database} if database else known.get((schema.upper(), table.upper()), set())
            if len(dbs) > 1:
                raise ValueError(f"it is in {sorted(dbs)}: say which with database=...")
            db = next(iter(dbs), "EARLIER")    # not in the catalog: kept under this name
            mark = os.path.join(work_dir, "deid", db, schema, f"{table}.json")
            if os.path.exists(mark) and os.path.isdir(dest) and not replace:
                with open(mark) as f:
                    if json.load(f).get("source") != "earlier run":
                        counts["kept"] += 1
                        say(f"[{i}/{len(names)}] {table}: this tool already made it, kept (replace=True takes the earlier one)")
                        continue
            rows, files = _rows(src)
            if not files:
                raise ValueError("no Parquet file in it")
            same = os.path.abspath(src) == os.path.abspath(dest)
            if not same and os.path.isdir(dest):
                if _rows(dest)[0] == rows and not replace:
                    same = True    # copied before
                elif not replace:
                    raise ValueError(f"the lake already has it with {_rows(dest)[0]:,} rows, the source has {rows:,} (replace=True overwrites)")
            if not same:
                size = sum(os.path.getsize(f) for f in files)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if shutil.disk_usage(os.path.dirname(dest)).free < 2 * size:
                    raise ValueError("not enough free disk")
                shutil.rmtree(dest + ".copying", ignore_errors=True)
                if os.path.isdir(src):
                    shutil.copytree(src, dest + ".copying")
                else:
                    os.makedirs(dest + ".copying")
                    shutil.copy2(src, os.path.join(dest + ".copying", "part-00000.parquet"))
                if _rows(dest + ".copying")[0] != rows:
                    shutil.rmtree(dest + ".copying", ignore_errors=True)
                    raise ValueError("the copy has another row count than the source; removed")
                shutil.rmtree(dest, ignore_errors=True)
                os.replace(dest + ".copying", dest)
            columns = len(pq.ParquetFile(_rows(dest)[1][0]).schema_arrow.names)
            write_status(mark, {"status": "ok", "source": "earlier run", "database": db, "schema": schema, "lake_schema": schema,
                           "table": table, "rows": rows, "columns": columns, "dropped": [], "deidentified": 0,
                           "dates_set_to_null": {}, "path": dest,
                           "finished": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(src)))})
            counts["adopted"] += 1
            say(f"[{i}/{len(names)}] {table}: {rows:,} rows, {columns} columns" + ("" if not same else "  (already in its place)"))
        except Exception as e:
            counts["failed"] += 1
            say(f"[{i}/{len(names)}] {table}: FAILED: {str(e)[:200]}")
    say(f"SUMMARY: {dict(counts)}")
    duckdb_file(work_dir=work_dir, say=say)
    return dict(counts)


def adopt_background(source, schema, **options):
    """adopt() in the background, so the notebook stays free. Progress goes to <work_dir>/adopt.log: adopt_progress()."""
    from profiler import spawn
    return spawn(adopt, os.path.join(options.get("work_dir", WORK_DIR), "adopt.log"), source, schema, **options)


def adopt_progress(work_dir=WORK_DIR, n=15):
    from profiler import tail
    tail(os.path.join(work_dir, "adopt.log"), n)


def _fill(con, done):
    """Make the views <SCHEMA>.<TABLE> and the table deid_status in an open DuckDB database."""
    name = lambda s: '"' + s.replace('"', '""') + '"'
    rows, broken = [], []
    for s in done:    # one table that cannot be read (no file yet, a damaged file) must not stop the others
        schema = s.get("lake_schema") or s["schema"]
        files = os.path.join(s["path"], "**", "*.parquet").replace("'", "''")    # also in subfolders (a table written in parts)
        try:
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {name(schema)}")
            con.execute(f"CREATE OR REPLACE VIEW {name(schema)}.{name(s['table'])} AS SELECT * FROM read_parquet('{files}')")
            rows.append([s["database"], s["schema"], schema, s["table"], s["rows"], s["columns"], len(s["dropped"]), s["deidentified"],
                         sum(s["dates_set_to_null"].values()), s["finished"], s["path"], s.get("source", "deid_lake")])
        except Exception as e:
            broken.append(f"{schema}.{s['table']}: {str(e)[:120]}")
    con.execute("BEGIN")
    try:
        con.execute("CREATE TABLE IF NOT EXISTS deid_status (database VARCHAR, schema VARCHAR, lake_schema VARCHAR, \"table\" VARCHAR, "
                    "rows BIGINT, columns INTEGER, dropped INTEGER, deidentified INTEGER, dates_set_to_null BIGINT, "
                    "finished VARCHAR, path VARCHAR, source VARCHAR)")
        con.execute("DELETE FROM deid_status")
        if rows:
            con.executemany("INSERT INTO deid_status VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return broken


def ui(work_dir=WORK_DIR, path=UI_FILE, port=4213, every=30):
    """
    Serve the official DuckDB UI (a notebook-like page with a table tree) on http://localhost:<port>
    of this machine, with every finished table as a view <SCHEMA>.<TABLE>. It runs until it is
    stopped, and looks every `every` seconds for tables that deid() has finished since.
    Start it in a terminal so that it outlives the notebook:
        nohup python ~/deid_lake/lake.py > ~/deid_lake/ui.log 2>&1 &
    or keep it running as a service that also starts at boot: bash ~/deid_lake/ui_service.sh
    The queries run on this machine. The page itself is fetched by this machine from
    ui.duckdb.org, and the first start downloads the "ui" extension from extensions.duckdb.org.
    The UI keeps its own notebooks in `path`; that file cannot be opened by another program
    while this runs (other programs use lake.duckdb, see duckdb_file()).
    """
    import duckdb
    con = duckdb.connect(path)
    con.execute("INSTALL ui")
    con.execute("LOAD ui")
    con.execute(f"SET ui_local_port = {int(port)}")
    seen, started, said, note = None, False, None, None
    while True:
        try:    # whatever goes wrong while looking for new tables, the UI stays up
            done = [s for s in status(work_dir) if os.path.isdir(s["path"])]
            now = sorted((s["path"], s["finished"]) for s in done)
            if now != seen:
                broken = _fill(con, done)
                seen = now if not broken else None    # a table that could not be read is tried again
                note = f"{len(done) - len(broken)} tables" + (f"; not readable yet: {'; '.join(broken[:5])}" if broken else "")
        except Exception as e:
            note = f"could not look for new tables: {str(e)[:300]}"
        if note != said:    # say a thing once, not every round
            print(time.strftime("%Y-%m-%d %H:%M:%S"), note, flush=True)
            said = note
        if not started:
            con.execute("CALL start_ui_server()")
            started = True
            print(f"DuckDB UI: http://localhost:{port}", flush=True)
        time.sleep(every)


def duckdb_file(path=DUCK_FILE, work_dir=WORK_DIR, say=print):
    """
    Write the DuckDB file of the lake: a view <SCHEMA>.<TABLE> for every finished table that is
    still on disk, and the table deid_status. The views read the Parquet files in place, so the
    file is small and a table that is written again shows its new rows without a new file.
    Returns how many tables it holds (None when the duckdb package is missing).
    """
    try:
        import duckdb
    except ImportError:
        say("no DuckDB file: the duckdb package is missing (pip install duckdb)")
        return None
    done = [s for s in status(work_dir) if os.path.isdir(s["path"])]
    new = path + ".new"    # built next to the old file and swapped in, so an open tool is not disturbed
    if os.path.exists(new):
        os.remove(new)
    con = duckdb.connect(new)
    try:
        broken = _fill(con, done)
    finally:
        con.close()
    for line in broken:
        say(f"  not readable, left out: {line}")
    os.replace(new, path)
    say(f"DuckDB file: {len(done) - len(broken)} tables -> {path}")
    return len(done)


if __name__ == "__main__":
    ui()
