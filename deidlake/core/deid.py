# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Deidentify the tables that have a finished map (review.build_map) and write them to the lake.

Usage in a notebook (spark = the Spark NLP for Healthcare session):
    from deid import preview, deid, background, progress

    set_shift(MY_DAYS, MY_SECONDS)    # once: saves the date shift on this machine; then remove this line
    preview(spark, "MY_SCHEMA", "MY_TABLE")
    deid(spark, schemas=["MY_SCHEMA"])
    background(spark)   # notebook stays free
    progress()

Per table:
  1. unload the kept columns to <work_dir>/tmp (raw data, temporary)
  2. write text dates as ISO dates, so that they are shifted and not skipped;
     write text ages ("67y", "3 months") as whole years, so that they are changed and not skipped
  3. StructuredDeidentification (same settings as before: faker, fixed seed, days / seconds)
  4. write <lake_dir>/<SCHEMA>/data/deid_tables/<TABLE>.parquet
  5. check the row count, then delete the raw copy (a table that failed or was stopped keeps
     it, and the next run starts from it instead of downloading again)
A table is only processed when every column of it is in the map. Columns mapped to "drop"
are never unloaded. A table with a free_text column is not processed yet: it waits until free
text can be deidentified (see free_text in deid() for the other choices).
Result per table: <work_dir>/deid/<DB>/<SCHEMA>/<TABLE>.json (names and counts, no values).
"""

import glob
import json
import os

import connection
import re
import shutil
import threading
import time
from collections import Counter
from decimal import Decimal, InvalidOperation

import pyarrow.parquet as pq

from discover import WORK_DIR, deid_path, selector
from profiler import as_of, spawn, tail
from unload import live_columns, row_count, unload

DATE_ENTITIES = ("date", "timestamp")
# the client's own masks: every filled value becomes the same stand-in, as the client hides it in its copies
STARS, MASK_DATE, MASK_NUMBER = "******", "0001-01-01", -1
MASK_ENTITIES = ("masked_stars", "masked_date", "masked_number")
# the date shift: with it the dates can be shifted back, so it is kept out of notebooks, in a file next to this one
SHIFT_FILE = os.environ.get("DEID_LAKE_SHIFT") or os.path.join(os.environ.get("DEID_LAKE_HOME") or os.path.dirname(os.path.abspath(__file__)), "shift.json")
MAX_BAD_DATES = 0.01    # more than this share of unreadable dates in a column stops the table
ISO = r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}:\d{2})?$"
AGE = re.compile(r"^(\d+)(?:\.\d+)?\s*([a-z/]*)\.?$")
AGE_UNITS = {1: ("", "y", "yr", "yrs", "year", "years", "yo", "y/o"),    # how many of the unit make a year
             12: ("m", "mo", "mos", "mth", "mths", "month", "months"),
             52: ("w", "wk", "wks", "week", "weeks"),
             365: ("d", "dy", "day", "days"),
             8760: ("h", "hr", "hrs", "hour", "hours")}
PER_YEAR = {unit: n for n, units in AGE_UNITS.items() for unit in units}


def date_rules(day_first=False):
    """
    (pattern, replacement) pairs, applied in order, that turn text dates into ISO dates.
    99/99/9999 is read as month/day/year unless day_first is set. Eight digits are read as
    year-month-day when they start with a year (18.., 19.., 20..), else as month-day-year.
    """
    year, month, day = r"((?:18|19|20)\d{2})", r"(0[1-9]|1[0-2])", r"(0[1-9]|[12]\d|3[01])"
    return [(f"^{year}{month}{day}$", "$1-$2-$3"),                               # 20200131
            (f"^{year}{month}{day}" + r"(\d{2})(\d{2})(\d{2})(\.\d+)?$", "$1-$2-$3 $4:$5:$6"),    # 20200131102030
            (f"^{day}{month}{year}$", "$3-$2-$1") if day_first else (f"^{month}{day}{year}$", "$3-$1-$2"),    # 01312020
            (r"^(\d{4})/(\d{2})/(\d{2})", "$1-$2-$3"),                          # 2020/01/31 ...
            (r"^(\d{2})[/-](\d{2})[/-](\d{4})", "$3-$2-$1" if day_first else "$3-$1-$2"),
            (r"^(\d{4}-\d{2}-\d{2}),? +", "$1 "),                              # "date, time"
            (r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?) ?(?:Z|[+-]\d{2}:?\d{2})$", "$1"),    # time zone offset: the clock time is kept
            (r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})\.\d+$", "$1"),         # fractional seconds
            (r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})$", "$1:00")]                 # no seconds


DATE_ONLY = (r"^(\d{4}-\d{2}-\d{2})[ T]\d{2}:\d{2}:\d{2}$", "$1")    # for a column decided as "date": drop the time

# Year-month values ("2020-01", "202001", "01/2020", "Jan-2020", "2020 JAN"): read as the 1st of the month, shifted
# like any date, then written back as a year-month in the same form. A helper column COLUMN__ym holds each value's form.
YM_HELPER = "__ym"
_YEAR = r"((?:18|19|20)\d{2})"
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
YEAR_MONTH_FORMS = [    # (form, pattern on the trimmed value, the month number from the match, the year from the match)
    ("YM", f"^{_YEAR}(0[1-9]|1[0-2])$", 2, 1),                                    # 202001
    ("Y-M", f"^{_YEAR}([-/.])(0[1-9]|1[0-2])$", 3, 1),                            # 2020-01 2020/01 2020.01
    ("Y-m", f"^{_YEAR}([-/.])([1-9])$", 3, 1),                                    # 2020-1
    ("M-Y", f"^(0[1-9]|1[0-2])([-/.])" + _YEAR + "$", 1, 3),                      # 01/2020 01-2020
    ("m-Y", f"^([1-9])([-/.])" + _YEAR + "$", 1, 3),                              # 1/2020
    ("Mon-Y", r"^([A-Za-z]{3})([-/ ])" + _YEAR + "$", 1, 3),                      # Jan-2020 JAN 2020
    ("Y-Mon", f"^{_YEAR}([-/ ])" + r"([A-Za-z]{3})$", 3, 1)]                      # 2020-Jan


def _clean_dates(df, columns, day_first, date_only=(), ready=()):
    """
    Normalize the date columns. Returns (df, {column: [unreadable, non_null]}).
    The columns in date_only (entity "date", not "timestamp") lose their time of day.
    The columns in ready are dates and timestamps by type: Snowflake wrote them as ISO text
    (see unload.build_select), so they need no rules and no check, which saves a pass over the table.
    A value that is still not an ISO date would pass through deid unchanged. If it has a
    digit it may be a real date in another format, so it is set to null; text such as
    "unknown" is kept.
    """
    from pyspark.sql import functions as F

    string = {f.name for f in df.schema.fields if f.dataType.simpleString() == "string"}
    for c in columns:
        if c in string and c in ready and c in date_only:
            df = df.withColumn(c, F.regexp_replace(F.col(c), *DATE_ONLY))
    columns = [c for c in columns if c in string and c not in ready]
    if not columns:
        return df, {}
    for c in columns:
        df, value = _year_month_in(df, c)
        for pattern, replacement in date_rules(day_first) + ([DATE_ONLY] if c in date_only else []):
            value = F.regexp_replace(value, pattern, replacement)
        df = df.withColumn(c, value)
    bad = lambda c: ~F.col(c).rlike(ISO) & F.col(c).rlike(r"\d")
    counts = df.agg(*[F.sum(F.when(bad(c), 1).otherwise(0)).alias(f"bad_{i}") for i, c in enumerate(columns)],
                    *[F.count(F.col(c)).alias(f"n_{i}") for i, c in enumerate(columns)]).first()
    report = {c: [int(counts[f"bad_{i}"] or 0), int(counts[f"n_{i}"])] for i, c in enumerate(columns)}
    for c in columns:
        df = df.withColumn(c, F.when(bad(c), F.lit(None)).otherwise(F.col(c)))
    return df, report


def _year_month_in(df, c):
    """
    The column's value with its year-months as the 1st of the month ("2020-01" -> "2020-01-01"), and the
    df with the helper column c + YM_HELPER: the form of each year-month ("Y-M|-|Mon"), null for other values.
    """
    from pyspark.sql import functions as F

    value, form, iso = F.trim(F.col(c)), F.lit(None).cast("string"), None
    month_of = lambda m: F.lpad(m, 2, "0")
    for name, pattern, mi, yi in reversed(YEAR_MONTH_FORMS):    # the first form that matches wins
        hit = value.rlike(pattern)
        month, year = F.regexp_extract(value, pattern, mi), F.regexp_extract(value, pattern, yi)
        sep = F.regexp_extract(value, pattern, 2) if "-" in name else F.lit("")
        if "Mon" in name:    # the case of the name is kept: Jan / JAN / jan
            case = F.when(month == F.upper(month), "U").when(month == F.lower(month), "L").otherwise("T")
            number = F.lit(None).cast("string")
            for i, mon in enumerate(_MONTHS, 1):
                number = F.when(F.upper(month) == mon, f"{i:02d}").otherwise(number)
            hit, month = hit & number.isNotNull(), number
        else:
            case = F.lit("")
        form = F.when(hit, F.concat_ws("|", F.lit(name), sep, case)).otherwise(form)
        new = F.concat_ws("-", year, month_of(month), F.lit("01"))
        iso = F.when(hit, new).otherwise(iso if iso is not None else value)
    return df.withColumn(c + YM_HELPER, form), iso


def _year_months_back(df):
    """After the shift: each year-month written back in its own form from the shifted date; the helper columns go."""
    from pyspark.sql import functions as F

    for helper in [h for h in df.columns if h.endswith(YM_HELPER) and h[:-len(YM_HELPER)] in df.columns]:
        c, form = helper[:-len(YM_HELPER)], F.col(helper)
        name, sep, case = (F.split(form, r"\|").getItem(i) for i in range(3))
        shifted = F.col(c).cast("string")
        year, month = F.substring(shifted, 1, 4), F.substring(shifted, 6, 2)
        mon = F.date_format(F.to_date(F.substring(shifted, 1, 10)), "MMM")
        mon = F.when(case == "U", F.upper(mon)).when(case == "L", F.lower(mon)).otherwise(mon)
        unpadded = F.col(c).cast("string").substr(6, 2).cast("int").cast("string")
        back = (F.when(name == "YM", F.concat(year, month))
                .when(name == "Y-M", F.concat(year, sep, month))
                .when(name == "Y-m", F.concat(year, sep, unpadded))
                .when(name == "M-Y", F.concat(month, sep, year))
                .when(name == "m-Y", F.concat(unpadded, sep, year))
                .when(name == "Mon-Y", F.concat(mon, sep, year))
                .when(name == "Y-Mon", F.concat(year, sep, mon)))
        readable = shifted.rlike(r"^\d{4}-\d{2}-\d{2}")
        df = df.withColumn(c, F.when(form.isNotNull() & readable, back).otherwise(F.col(c))).drop(helper)
    return df


def age_years(value):
    """
    A text age as whole years: "67y" -> "67", "67 Years" -> "67", "18 m" -> "1", "12 days" -> "0".
    Text without a digit ("unknown") is kept. A value with a digit that cannot be read
    returns None: it would pass through deid unchanged, so it must not reach the lake.
    """
    if value is None:
        return None
    text = value.strip().lower()
    m = AGE.match(text)
    if m and m.group(2) in PER_YEAR:
        return str(int(m.group(1)) // PER_YEAR[m.group(2)])
    return None if re.search(r"\d", text) else value


def _not_years(value):
    """True for an age that age_years() converts from months, weeks, days or hours."""
    m = AGE.match((value or "").strip().lower())
    return bool(m and PER_YEAR.get(m.group(2), 1) > 1)


def _clean_ages(df, columns):
    """
    Normalize the text age columns with age_years(). Number columns are left as they are.
    Returns (df, {column: [unreadable, non_null, converted from another unit]}).
    """
    from pyspark.sql import functions as F

    string = {f.name for f in df.schema.fields if f.dataType.simpleString() == "string"}
    columns = [c for c in columns if c in string]
    if not columns:
        return df, {}
    years, other = F.udf(age_years, "string"), F.udf(_not_years, "boolean")
    for c in columns:
        df = df.withColumn(f"{c}__age", years(F.col(c)))
    lost = lambda c: F.col(c).isNotNull() & F.col(f"{c}__age").isNull()
    counts = df.agg(*[F.sum(F.when(lost(c), 1).otherwise(0)).alias(f"bad_{i}") for i, c in enumerate(columns)],
                    *[F.count(F.col(c)).alias(f"n_{i}") for i, c in enumerate(columns)],
                    *[F.sum(F.when(other(F.col(c)), 1).otherwise(0)).alias(f"other_{i}") for i, c in enumerate(columns)]).first()
    report = {c: [int(counts[f"bad_{i}"] or 0), int(counts[f"n_{i}"]), int(counts[f"other_{i}"] or 0)]
              for i, c in enumerate(columns)}
    names = df.columns[:-len(columns)]
    df = df.select([F.col(f"{c}__age").alias(c) if c in columns else F.col(c) for c in names])
    return df, report


def _whole(days, seconds):
    for name, value in (("days", days), ("seconds", seconds)):    # anything else and the library cannot be started
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError(f"{name} must be a whole number, got {type(value).__name__}")


def set_shift(days, seconds, replace=False, path=SHIFT_FILE):
    """
    Save the date shift (days) and the time shift (seconds) on this machine, readable by this
    user only. Do it once, with the values of the earlier projects, then remove the cell: deid()
    and preview() read the file. The values are never printed. A different shift than the saved
    one is refused, because tables made with the two would not match; replace=True overwrites.
    """
    _whole(days, seconds)
    if os.path.exists(path) and not replace:
        with open(path) as f:
            if json.load(f) != {"days": days, "seconds": seconds}:
                raise ValueError(f"another date shift is already saved in {path}. Tables made with two shifts do not match; "
                                 "set_shift(..., replace=True) overwrites it")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"days": days, "seconds": seconds}, f)
    os.chmod(path, 0o600)
    print(f"date shift saved to {path}; now remove the cell that holds the numbers")


def _shift(days, seconds, path=SHIFT_FILE):
    """The shift to use: the given one, else the saved one."""
    if days is None and seconds is None:
        if not os.path.exists(path):
            raise RuntimeError("no date shift yet: on our side run deid.set_shift(MY_DAYS, MY_SECONDS) once (the values of the "
                               "earlier projects); on the client side it comes with the handoff file")
        with open(path) as f:
            saved = json.load(f)
        days, seconds = saved["days"], saved["seconds"]
    _whole(days, seconds)
    return days, seconds


def _dates_by_type(columns):
    """The names in [(column, data_type)] that are dates or timestamps by their Snowflake type."""
    return {c for c, t in columns if t == "DATE" or t.startswith("TIMESTAMP")}


def _small_parts(spark):
    """
    Spark reads the table in parts of about 16 MB (its own choice is 128 MB): the parts finish
    sooner, so the progress lines say early how long a table takes.
    A table with many text date columns can log a long "ERROR CodeGenerator: failed to compile":
    Spark then goes on without the generated code, the table is still written correctly.
    """
    try:
        spark.conf.set("spark.sql.files.maxPartitionBytes", "16m")
        spark.conf.set("spark.sql.codegen.wholeStage", "true")
    except Exception:
        pass


def _watch(spark, say, every=60):
    """
    While Spark works on a table, say once a minute how many parts are finished and about how
    long the rest takes (only when the number changed). Returns the function that ends it.
    """
    stop, seen, last = threading.Event(), {}, [None]

    def loop():
        tracker = spark.sparkContext.statusTracker()
        while not stop.wait(every):
            try:
                stages = [s for s in map(tracker.getStageInfo, tracker.getActiveStageIds()) if s]
            except Exception:
                continue
            for s in stages:
                began = seen.setdefault(s.stageId, time.time())
                done, total = s.numCompletedTasks, s.numTasks
                if not done or (s.stageId, done) == last[0]:
                    continue
                last[0] = (s.stageId, done)
                left = (time.time() - began) * (total - done) / done / 60
                say(f"    Spark step {s.stageId}: {done:,} of {total:,} parts finished, about {left:.0f} min left for this step")

    threading.Thread(target=loop, daemon=True).start()
    return stop.set


def _client_mask(spark, df, table_map):
    """The client's own masks; an empty cell stays as it is.
    masked_stars: every filled value becomes ****** (a column that is not text becomes text).
    masked_number: every filled value becomes -1, in its own type.
    masked_date: every filled value becomes 0001-01-01 in its own type; a text keeps its time part, zeroed
    (1957-12-28 00:00:00.000 -> 0001-01-01 00:00:00.000)."""
    from pyspark.sql import functions as F

    types = {f.name: f.dataType.simpleString() for f in df.schema.fields}
    for c, e in table_map.items():
        if e not in MASK_ENTITIES or c not in df.columns:
            continue
        kind, text = types[c], F.col(c).cast("string")
        empty = F.col(c).isNull() | (F.trim(text) == "")
        if e == "masked_stars":
            df = df.withColumn(c, F.when(empty, text).otherwise(F.lit(STARS)))
            continue
        if e == "masked_number":    # in its own type: a number stays a number, a text gets the text "-1"
            df = df.withColumn(c, F.when(empty, F.col(c)).otherwise(F.lit(MASK_NUMBER).cast(kind)))
            continue
        if kind == "date" or kind.startswith("timestamp"):
            # year 1 is before 1582: Spark refuses to write it unless told to write the dates as they are
            spark.conf.set("spark.sql.parquet.datetimeRebaseModeInWrite", "CORRECTED")
            spark.conf.set("spark.sql.parquet.int96RebaseModeInWrite", "CORRECTED")
            new = F.to_date(F.lit(MASK_DATE)) if kind == "date" else F.to_timestamp(F.lit(MASK_DATE + " 00:00:00"))
            df = df.withColumn(c, F.when(F.col(c).isNull(), F.col(c)).otherwise(new))
        else:
            new = F.when(text.rlike(r"^\d{4}-\d{2}-\d{2}"),
                         F.concat(F.lit(MASK_DATE), F.regexp_replace(F.substring(text, 11, 1000), r"\d", "0"))).otherwise(F.lit(MASK_DATE))
            df = df.withColumn(c, F.when(empty, text).otherwise(new))
    return df


def _obfuscate(spark, df, table_map, days, seconds, seed):
    from sparknlp_jsl.structured_deidentification import StructuredDeidentification

    df = _client_mask(spark, df, table_map)
    column_map = {c: e for c, e in table_map.items() if e and e not in MASK_ENTITIES and c in df.columns}
    if not column_map:
        return df
    _whole(days, seconds)
    obfuscator = StructuredDeidentification(
        spark, column_map, obfuscateRefSource="faker", unnormalizedDateMode="skip",
        columnsSeed={c: seed for c in column_map}, seconds=seconds, days=days)
    return obfuscator.obfuscateColumns(df, outputAsArray=False)


def _columns(cur, db, schema, table, table_map, free_text):
    """
    The map against the table as it is now. Only the columns of the map are read: a column the table has
    and the map does not (the table was loaded again with a new column) is left out of the download and
    of the lake, and named in the status; it gets into the lake after it is profiled, decided and approved.
    Returns (columns to unload, map of those, dropped names, columns not in the map).
    """
    if "drop" in table_map.values() or free_text == "drop":
        raise RuntimeError("a column is mapped to drop: columns are never dropped in deid, decide masked (build the map again)")
    live = live_columns(cur, db, schema, table)
    new = [c for c, _ in live if c not in table_map]
    live = [(c, t) for c, t in live if c in table_map]
    if not live:
        raise RuntimeError("none of the columns of the map is in the table now")
    gone = lambda c: table_map[c] == "drop" or (table_map[c] == "free_text" and free_text == "drop")
    keep = [(c, t) for c, t in live if not gone(c)]
    if not keep:
        raise RuntimeError("every column is dropped")
    return keep, {c: table_map[c] for c, _ in keep}, [c for c, _ in live if gone(c)], new


def _raw_dir(work_dir, db, schema, table):
    return os.path.join(work_dir, "tmp", db, schema, table)


DOWNLOADED = "_downloaded.json"    # in a raw folder: the download is whole; Spark skips files that start with _


def _downloaded(raw, columns):
    """
    Rows of a download that an earlier run left in the folder raw, or 0 when there is none to
    use: it must be whole (the note is written after the row count was checked against
    Snowflake), have the same columns and types as the table has now, and still hold every row.
    """
    try:
        with open(os.path.join(raw, DOWNLOADED)) as f:
            note = json.load(f)
        same = note.get("columns") in (None, [list(c) for c in columns])    # no columns: marked by hand (extras.py keep)
        same = same and (note.get("columns") is None or note.get("as_of", "") == as_of())    # read at another moment: download again
        return note["rows"] if same and row_count(raw) == note["rows"] else 0
    except (OSError, ValueError, KeyError):
        return 0


def _status_path(work_dir, db, schema, table):
    return os.path.join(work_dir, "deid", db, schema, f"{table}.json")


def load_maps(work_dir=WORK_DIR, schemas=None, tables=None):
    """[(database, schema, table, {column: entity})] from the deid_map.json files, filtered."""
    keep, out = selector(schemas), []
    for path in sorted(glob.glob(os.path.join(work_dir, "mapping", "*", "*", "deid_map.json"))):
        db, schema = path.split(os.sep)[-3:-1]
        with open(path) as f:
            for table, table_map in json.load(f).items():
                if keep(schema, table, db) and (not tables or table in tables):
                    # rule_based_free_text is free text too: it waits (or is masked / left out) the same way for now
                    table_map = {c: "free_text" if e == "rule_based_free_text" else e for c, e in table_map.items()}
                    out.append((db, schema, table, table_map))
    return out


def deid_table(spark, db, schema, table, table_map, days, seconds, work_dir=WORK_DIR,
               seed=10, free_text="skip", day_first=False, repartition=None, keep_raw=False, say=print, folder=None):
    """
    Unload, deidentify and write one table. Returns its status dict (also saved as JSON).
    folder = name of the output folder, if it is not the schema name.
    """
    import snowflake.connector

    start, raw, out = time.time(), _raw_dir(work_dir, db, schema, table), deid_path(folder or schema, table)
    watched, finished = (lambda: None), False
    if free_text == "skip" and "free_text" in table_map.values():
        return {"status": f"waiting: {list(table_map.values()).count('free_text')} free_text columns, free text is not deidentified yet"}
    try:
        with connection.connect() as conn, conn.cursor() as cur:
            keep, kept_map, dropped, new = _columns(cur, db, schema, table, table_map, free_text)
            if new:
                say(f"    {len(new)} columns of the table are not in the map and are not read (new in the table): {new[:10]}")
            rows, got = _downloaded(raw, keep), time.time()
            if rows:
                say(f"    using the download of an earlier run ({rows:,} rows), nothing is downloaded again")
                download = None    # nothing downloaded this time
            else:
                rows = unload(cur, db, schema, table, raw, keep, say=say)
                download = round((time.time() - got) / 60, 1)
                if rows:
                    with open(os.path.join(raw, DOWNLOADED), "w") as f:    # written last: the download is whole and counted
                        json.dump({"rows": rows, "columns": [list(c) for c in keep], "as_of": as_of()}, f)
        if not rows:
            return {"status": "skipped: empty"}

        _small_parts(spark)
        watched = _watch(spark, say)
        df = spark.read.parquet(raw)
        if repartition:
            df = df.repartition(repartition)
        df, dates = _clean_dates(df, [c for c, e in kept_map.items() if e in DATE_ENTITIES], day_first,
                                  [c for c, e in kept_map.items() if e == "date"], _dates_by_type(keep))
        too_many = {c: bad for c, (bad, n) in dates.items() if bad > MAX_BAD_DATES * max(n, 1)}
        if too_many:
            raise RuntimeError(f"date columns with too many unreadable values (column: count): {too_many}")
        df, ages = _clean_ages(df, [c for c, e in kept_map.items() if e == "age"])
        too_many = {c: a[0] for c, a in ages.items() if a[0] > MAX_BAD_DATES * max(a[1], 1)}
        if too_many:
            raise RuntimeError(f"age columns with too many unreadable values (column: count): {too_many}")
        kept_map = {c: (("masked" if free_text == "mask" else "") if e == "free_text" else e) for c, e in kept_map.items()}
        _year_months_back(_obfuscate(spark, df, kept_map, days, seconds, seed)).write.mode("overwrite").parquet(out)
        spark.catalog.clearCache()

        written = row_count(out)
        if written != rows:
            shutil.rmtree(out, ignore_errors=True)    # never leave a wrong table in the lake
            raise RuntimeError(f"row count mismatch: unloaded {rows:,}, written {written:,}; output removed")
        finished = True
        return {"status": "ok", "rows": rows, "columns": len(keep), "dropped": dropped, "path": out, "as_of": as_of() or None,
                "not_in_map": new,
                "dates_set_to_null": {c: bad for c, (bad, _) in dates.items() if bad},
                "ages_set_to_null": {c: a[0] for c, a in ages.items() if a[0]},
                "ages_from_other_units": {c: a[2] for c, a in ages.items() if a[2]},
                "deidentified": sum(bool(e) for e in kept_map.values()),
                "minutes": round((time.time() - start) / 60, 1),    # all of it, the download too
                "download_minutes": download}
    finally:
        watched()
        if finished and not keep_raw:    # a table that failed keeps its download: the next run starts from it
            shutil.rmtree(raw, ignore_errors=True)


@connection.old_call
def deid(spark, days=None, seconds=None, schemas=None, tables=None, work_dir=WORK_DIR,
         restart=False, say=print, folders=None, **options):
    """
    Deidentify every table that has a map and matches the filters; smallest tables first.
      days / seconds   : leave them out: the shift saved with set_shift() is used
      schemas / tables : as in profile(); schemas can be {schema: [tables]}
      restart          : process again even if the table is already done
      folders          : {"MY_DB.MY_SCHEMA": "MY_FOLDER"} = write that schema to
                         .../schemas/MY_FOLDER/ and name it MY_FOLDER in the lake. Needed when
                         two databases have a schema of the same name.
      options          : seed, day_first, repartition, keep_raw, and free_text = what happens to free_text columns:
                         "skip" (default) a table with such a column waits, it is not written; "mask" the
                         column stays and its whole value is masked; "drop" the column is left out;
                         "keep" the text is written as it is (PHI)
    Resumes: tables that are done are skipped. A failure in one table does not stop the others.
    """
    days, seconds = _shift(days, seconds)
    todo = load_maps(work_dir, schemas, tables)
    folders = {k.upper(): v for k, v in (folders or {}).items()}
    for name in folders.values():
        if not name.replace("_", "").isalnum():
            raise ValueError(f"folder name {name!r}: use letters, digits and _ only")
    folder = lambda db, schema: folders.get(f"{db}.{schema}".upper(), schema)
    homes = {}
    for db, schema, _, _ in todo:    # the output path has no database part
        homes.setdefault(folder(db, schema).upper(), set()).add((db, schema))
    clash = {f: sorted(".".join(k) for k in d) for f, d in homes.items() if len(d) > 1}
    if clash:
        raise RuntimeError(f"these schemas would share one output folder: {clash}. Give one of them its own "
                           'folder: folders={"MY_DB.MY_SCHEMA": "MY_FOLDER"}')

    size = {}
    catalog = os.path.join(work_dir, "catalog", "tables.parquet")
    if os.path.exists(catalog):
        size = {(t["database"], t["schema"], t["table"]): t["bytes"] or 0 for t in pq.read_table(catalog).to_pylist()}
    todo.sort(key=lambda t: size.get(t[:3], 0))

    waiting = sum("free_text" in t[3].values() for t in todo) if options.get("free_text", "skip") == "skip" else 0
    say(f"{len(todo)} tables with a map" + (f"; {waiting} of them have free_text columns and wait for the free text step" if waiting else ""))
    counts = {}
    for i, (db, schema, table, table_map) in enumerate(todo, 1):
        path, start = _status_path(work_dir, db, schema, table), time.time()
        if os.path.exists(path) and os.path.isdir(deid_path(folder(db, schema), table)) and not restart:
            result = {"status": "skipped: already done"}
        elif shutil.disk_usage(work_dir).free < 3 * size.get((db, schema, table), 0):
            result = {"status": "skipped: not enough free disk"}
        else:
            try:
                result = deid_table(spark, db, schema, table, table_map, days, seconds,
                                    work_dir=work_dir, say=say, folder=folder(db, schema), **options)
            except Exception as e:
                result = {"status": f"failed: {str(e)[:300]}"}
            if result["status"] == "ok":
                from lake import write_status    # in one step: the UI server may be reading
                write_status(path, dict(result, database=db, schema=schema, table=table, lake_schema=folder(db, schema),
                                        finished=time.strftime("%Y-%m-%d %H:%M:%S")))
        note = result["status"]
        if note == "ok":
            lost = sum(result["dates_set_to_null"].values())
            note = (f"ok, {result['rows']:,} rows, {result['columns']} columns ({result['deidentified']} deidentified, "
                    f"{len(result['dropped'])} dropped)" + (f", {lost:,} unreadable dates set to null" if lost else ""))
        say(f"[{i}/{len(todo)}] {db}.{schema}.{table}: {note}  {time.time() - start:.0f}s")
        counts[result["status"].split(":")[0]] = counts.get(result["status"].split(":")[0], 0) + 1
    say(f"SUMMARY: {counts}")
    try:    # the lake file for DuckDB tools (see lake.py) follows every run
        from lake import duckdb_file
        duckdb_file(work_dir=work_dir, say=say)
    except Exception as e:
        say(f"DuckDB file not written: {str(e)[:200]}")
    return counts


@connection.old_call
def background(spark, **options):
    """Run deid() in the background. Progress goes to <work_dir>/deid.log; read it with progress()."""
    return spawn(deid, os.path.join(options.get("work_dir", WORK_DIR), "deid.log"), spark, **options)


def progress(work_dir=WORK_DIR, n=15):
    tail(os.path.join(work_dir, "deid.log"), n)


def _as_text(value):
    """A value from pandas written the way Spark writes it as text (None for null)."""
    if value is None or value != value:
        return None
    if type(value).__name__ in ("bool", "bool_"):    # Python's or numpy's
        return str(value).lower()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex().upper()
    return str(value)


def _same_value(before, after):
    """Equal as text, or the same number written in another way ("1" and "1.0", "120" and "1.2E+2")."""
    if before == after or after is None:
        return before == after
    try:
        return Decimal(before) == Decimal(after)
    except InvalidOperation:
        return False


def _form(value):
    """The look of a value without the value: digits as 9, letters as A."""
    return "null" if value is None else re.sub(r"[A-Za-z]", "A", re.sub(r"\d", "9", value))[:40]


def _sample(spark, schema, table, days, seconds, n, work_dir, seed, free_text, day_first, at_random=False):
    """The map of one table tried on n rows from Snowflake, nothing written: a dict with the rows before and
    after (pandas, PHI: stays in this process), or None for an empty table."""
    import snowflake.connector
    from pyspark.sql import functions as F

    days, seconds = _shift(days, seconds)
    found = [m for m in load_maps(work_dir, [schema], [table])]
    if not found:
        raise RuntimeError("no map for this table: decide its columns and run build_map() first")
    if len(found) > 1:
        raise RuntimeError(f"this table is in {[f[0] for f in found]}: write the schema as \"MY_DB.{schema}\"")
    db, schema, _, table_map = found[0]
    notes = sorted(c for c, e in table_map.items() if e == "free_text")
    waits = bool(notes) and free_text == "skip"    # deid() will not write this table yet; its other columns are still tried
    if waits:
        free_text = "drop"    # here only: the free text itself is not downloaded for the try
    raw = _raw_dir(work_dir, db, schema, table + "__preview")
    try:
        with connection.connect() as conn, conn.cursor() as cur:
            keep, kept_map, dropped, new = _columns(cur, db, schema, table, table_map, free_text)
            how = "first"
            if at_random:    # rows from all over the table: the first rows often come from one load and look alike
                try:
                    rows, how = unload(cur, db, schema, table, raw, keep, limit=n, sample=True), "random"
                except snowflake.connector.errors.ProgrammingError as e:    # e.g. a view that cannot be sampled
                    print(f"    random sample not possible ({str(e).splitlines()[0][:120]}): the first {n} rows instead", flush=True)
            if how == "first":
                rows = unload(cur, db, schema, table, raw, keep, limit=n)
        if not rows:
            return None
        _small_parts(spark)
        df = spark.read.parquet(raw)
        types = {f.name: f.dataType.simpleString() for f in df.schema.fields}
        df, dates = _clean_dates(df, [c for c, e in kept_map.items() if e in DATE_ENTITIES], day_first,
                                  [c for c, e in kept_map.items() if e == "date"], _dates_by_type(keep))
        df, ages = _clean_ages(df, [c for c, e in kept_map.items() if e == "age"])
        text_columns = {c for c, e in kept_map.items() if e == "free_text"}
        kept_map = {c: (("masked" if free_text == "mask" else "") if e == "free_text" else e) for c, e in kept_map.items()}
        names = [c for c in df.columns if not c.endswith(YM_HELPER)]
        as_text = lambda c: F.hex(F.col(c)) if types[c] == "binary" else F.col(c).cast("string")    # bytes are compared as hex
        df = df.select(names + [as_text(c).alias(f"{c}__before") for c in names])
        out = _year_months_back(_obfuscate(spark, df, kept_map, days, seconds, seed))
        types_out = {f.name: f.dataType.simpleString() for f in out.schema.fields}
        # year 1 does not fit a Python or pandas date: the client's masked dates are read as text here
        out = out.select([F.col(c).cast("string").alias(c) if kept_map.get(c) == "masked_date" else F.col(c) for c in out.columns])
        pdf = out.toPandas()
    finally:
        shutil.rmtree(raw, ignore_errors=True)
    return {"db": db, "schema": schema, "table": table, "rows": rows, "how": how, "names": names, "kept_map": kept_map, "dropped": dropped,
            "not_in_map": new,
            "notes": notes, "waits": waits, "text_columns": text_columns, "dates": dates, "ages": ages, "types": types,
            "types_out": types_out, "pdf": pdf}


def _is_mask(entity, value):
    v = "" if value is None else str(value)
    if entity == "masked_number":
        try:
            return float(v) == MASK_NUMBER
        except ValueError:
            return False
    return v == STARS if entity == "masked_stars" else v.startswith(MASK_DATE)


def _column_result(t, c):
    """One column of a _sample: the share of its filled rows that changed, and notes on how they look (no values)."""
    text = lambda s: [_as_text(v) for v in s.tolist()]
    kept_map, dates, ages, types, types_out = t["kept_map"], t["dates"], t["ages"], t["types"], t["types_out"]
    before, after = text(t["pdf"][f"{c}__before"]), text(t["pdf"][c])
    filled = [(b, a) for b, a in zip(before, after) if b is not None and str(b).strip()]    # empty text has nothing to change
    if kept_map[c] in MASK_ENTITIES:    # set to the client's mask: changed, also where this copy had the mask already
        differ = [(b, a) for b, a in filled if _is_mask(kept_map[c], a)]
    else:
        differ = [(b, a) for b, a in filled if not _same_value(b, a)]
    changed = 100 * len(differ) / len(filled) if filled else None
    flag = "NOT CHANGED" if kept_map[c] and changed is not None and changed == 0 else "CHANGED WITHOUT AN ENTITY" if differ and not kept_map[c] else ""
    note = f", {dates[c][0]} unreadable dates" if dates.get(c, [0])[0] else ""
    if c in ages:
        note += f", {ages[c][0]} unreadable ages, {ages[c][2]} from months/weeks/days"
    if types_out.get(c) != types[c]:
        note += f", type {types[c]} -> {types_out.get(c)}"
    elif flag == "NOT CHANGED":
        note += f", type {types[c]}"    # e.g. a number type the library leaves as it is
    if kept_map[c] in MASK_ENTITIES:
        note += f"   (set to the client's mask {dict(masked_stars=STARS, masked_number=MASK_NUMBER).get(kept_map[c], MASK_DATE)})"
    elif kept_map[c] and len(differ) < len(filled):    # some (or all) rows came through as they were: how do those look?
        same = Counter(_form(b) or "(empty)" for b, a in filled if _same_value(b, a))
        note += f"; {sum(same.values())} rows unchanged, looking like " + ", ".join(f"{k!r} x{n}" for k, n in same.most_common(4))
    if c in t["text_columns"]:
        note += "   (free text: the whole value is masked for now)" if kept_map[c] else "   (free text, written as it is)"
    if differ and not kept_map[c]:    # no entity, and still not the same: show how the values look, not the values
        note += f"   <-- CHANGED WITHOUT AN ENTITY, looks like {_form(differ[0][0])!r} -> {_form(differ[0][1])!r}"
    return {"column": c, "entity": "free_text" if c in t["text_columns"] else kept_map[c] or "none", "filled": len(filled),
            "changed": len(differ), "changed_pct": None if changed is None else round(changed, 1), "flag": flag, "note": note,
            "pairs": filled}


@connection.old_call
def compare(spark, schema, table, n=10000, days=None, seconds=None, work_dir=WORK_DIR, seed=10, free_text="skip", day_first=False):
    """
    How much deid changes in one table, on n rows read again from Snowflake and deidentified the same way
    (same map, shift and seed; nothing written): per column the share of filled rows that changed, and for
    all of it the share of the filled cells of the PHI columns that changed and stayed the same.
    Counts and value shapes only. Returns a dict (None for an empty table).
    """
    t = _sample(spark, schema, table, days, seconds, n, work_dir, seed, free_text, day_first, at_random=True)
    if t is None:
        return None
    cols = [{k: v for k, v in _column_result(t, c).items() if k != "pairs"} for c in t["names"]]
    phi = [c for c in cols if c["entity"] != "none"]
    filled, changed = sum(c["filled"] for c in phi), sum(c["changed"] for c in phi)
    plain = [c for c in cols if c["entity"] == "none"]
    return {"rows": t["rows"], "sample": t["how"], "columns": cols, "not_in_map": t["not_in_map"],
            "phi_columns": len(phi), "phi_cells": filled, "phi_changed": changed,
            "phi_changed_pct": round(100 * changed / filled, 1) if filled else None,
            "plain_columns": len(plain), "plain_cells": sum(c["filled"] for c in plain),
            "plain_changed": sum(c["changed"] for c in plain),
            "not_changed": [c["column"] for c in cols if c["flag"] == "NOT CHANGED"],
            "changed_without_entity": [c["column"] for c in cols if c["flag"] == "CHANGED WITHOUT AN ENTITY"]}


@connection.old_call
def preview(spark, schema, table, days=None, seconds=None, n=20, show_values=False, work_dir=WORK_DIR,
            seed=10, free_text="skip", day_first=False):
    """
    Try the map of one table on n rows; nothing is written to the lake.
    Prints, per column, its entity and the share of rows that changed. A column without an entity
    ("none") must read "kept as it is"; 0% on a column with an entity means it is NOT deidentified.
    show_values=True also prints before / after values (PHI: do not screenshot).
    A table that waits because of free_text columns is tried without those columns.
    """
    t = _sample(spark, schema, table, days, seconds, n, work_dir, seed, free_text, day_first)
    if t is None:
        print("the table is empty")
        return
    if t["waits"]:
        notes = t["notes"]
        print(f"{table}: {t['rows']} rows, {len(t['names'])} columns tried. NOT WRITTEN BY deid() YET: it has {len(notes)} free_text "
              f"columns ({', '.join(notes[:8])}{', ...' if len(notes) > 8 else ''}) and waits until free text can be deidentified.")
    else:
        print(f"{table}: {t['rows']} rows, {len(t['names'])} columns kept, {len(t['dropped'])} dropped {t['dropped']}")
    for c in t["names"]:
        r = _column_result(t, c)
        kept = t["kept_map"][c]
        result = ("all null" if r["changed_pct"] is None else f"{r['changed_pct']:5.0f}% changed" if kept or r["changed"]
                  else "kept as it is")
        mark = "   <-- NOT CHANGED" if r["flag"] == "NOT CHANGED" else ""
        print(f"  {c:<40} {r['entity'] if r['entity'] == 'free_text' else kept or 'none':<12} {result}{r['note']}{mark}")
        if show_values and kept:
            for b, a in r["pairs"][:n]:
                print(f"      {b[:40]:<40} -> {(a or 'null')[:40]}")
