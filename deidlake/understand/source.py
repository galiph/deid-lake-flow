"""One way to read any database: every step asks its source, never the database itself, so that a step works the same
on Snowflake, DuckDB, PostgreSQL, SQL Server, MySQL, Oracle, ... A database's own SQL lives in its class here (or in
the pieces of dialect.py); Snowflake's Discover and Profile are the original tool's (deidlake/core).

config.yaml `source`:
    kind: snowflake     the Snowflake settings of the Config page (secrets/connection.env); its catalog and profiles
                        come from the Discover and Profile steps
    kind: duckdb        path: a DuckDB file (read only)
    kind: sqlalchemy    url_file: a file holding one SQLAlchemy URL (postgresql://..., mssql+pyodbc://..., oracle://...);
                        the URL holds the password, so it lives in secrets/ and is never shown

What a source gives:
    survey()                 every database and schema it sees, with counts (the first step)
    discover(work_dir, scope, databases)
                             the catalog of the scope: work/catalog/*.parquet (names and types, no data)
    profile(work_dir, scope, sample_rows, restart)
                             a profile per table, counted inside the database: work/profile/...
    catalog(keep)            tables and columns in the format of the Discover step (database, schema, table, ...)
    declared_keys()          foreign keys the database declares: [(child (db, schema, table, column), parent (...))]
    overlap(child, parent, n, numeric)
                             (distinct child values tried, how many of them the parent column holds): the database
                             compares, only the two counts come back
"""
from __future__ import annotations

import os
import re
from pathlib import Path

TEXT, NUMBER, FLOAT, DATE, TIMESTAMP, TIME, BOOLEAN, BINARY, OTHER = (
    "TEXT", "NUMBER", "FLOAT", "DATE", "TIMESTAMP_NTZ", "TIME", "BOOLEAN", "BINARY", "VARIANT")


def family(native: str) -> str:
    """a database's own type name -> the type names the profile and classify steps know (Snowflake's)"""
    t = (native or "").upper()
    if re.search(r"TIMESTAMP|DATETIME", t):
        return TIMESTAMP
    if t.startswith("DATE"):
        return DATE
    if t.startswith("TIME"):
        return TIME
    if re.search(r"BOOL|^BIT$", t):
        return BOOLEAN
    if re.search(r"FLOAT|DOUBLE|REAL", t):
        return FLOAT
    if re.search(r"INT|DECIMAL|NUMERIC|NUMBER|MONEY", t):
        return NUMBER
    if re.search(r"CHAR|TEXT|STRING|CLOB|UUID|ENUM|NAME", t):
        return TEXT
    if re.search(r"BLOB|BINARY|BYTEA|IMAGE|RAW", t):
        return BINARY
    return OTHER


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


class Source:
    kind = "?"
    dialect = None          # dialect.Dialect: the SQL pieces of the profile

    def catalog(self, keep):
        raise NotImplementedError

    def declared_keys(self):
        return []

    def views(self, databases=()):
        """[(db, schema, view, its SQL or None)]: the views' definitions (names and SQL text, no data)"""
        return []

    def _rows(self, sql):
        raise NotImplementedError

    def _table(self, db, schema, table):
        raise NotImplementedError

    def discover(self, work_dir, scope=None, databases=None, say=print):
        """the catalog of the scope (databases: only these), written as the Discover step's files"""
        import discover as core
        from . import profile
        keep = core.selector(scope)
        if databases:
            want = {d.upper() for d in databases}
            keep0 = keep
            keep = lambda s, t, db=None: (db or "").upper() in want and keep0(s, t, db)    # noqa: E731
        tables, columns = self.catalog(keep)
        profile.write_catalog(work_dir, tables, columns)
        say(f"{len(tables)} tables, {len(columns)} columns")
        return tables, columns

    def profile(self, work_dir, scope=None, sample_rows=1_000_000, restart=False, say=print):
        """a profile per table of the catalog in the scope, counted inside the database"""
        import discover as core
        from . import profile
        return profile.profile_all(self, work_dir, core.selector(scope), sample_rows, restart, say)

    def read_from(self, db, schema, table, work_dir):
        """the table in a FROM clause, for steps that read values (Rare values, Longest)"""
        return self._table(db, schema, table)

    def rare(self, work_dir, kind, scope=None, n=20, sample_rows=1_000_000, restart=False, only_review=False, say=print):
        """the tail ("tail") or the longest values ("longest") of the scope's columns, read inside the database"""
        import discover as core
        from . import rare
        return rare.read_all(self, work_dir, kind, core.selector(scope), n, sample_rows, restart, only_review, say)

    def overlap(self, child, parent, n, numeric):
        raise NotImplementedError

    def close(self):
        pass


class _SqlSource(Source):
    """a source spoken to with SQL strings (DuckDB, Snowflake): quoted names, LIMIT, ::VARCHAR"""

    def _rows(self, sql, params=None):
        raise NotImplementedError

    def _table(self, db, schema, table):
        return f"{_q(db)}.{_q(schema)}.{_q(table)}"

    def _value(self, col, numeric):
        return f"TRY_CAST({_q(col)} AS DOUBLE)" if numeric else f"TRIM(CAST({_q(col)} AS VARCHAR))"

    def overlap(self, child, parent, n, numeric):
        cd, cs, ct, cc = child
        pd, ps, pt, pc = parent
        cv, pv = self._value(cc, numeric), self._value(pc, numeric)
        sql = (f"WITH c AS (SELECT DISTINCT {cv} AS v FROM {self._table(cd, cs, ct)} WHERE {_q(cc)} IS NOT NULL LIMIT {int(n)}), "
               f"p AS (SELECT DISTINCT {pv} AS v FROM {self._table(pd, ps, pt)} WHERE {_q(pc)} IS NOT NULL) "
               f"SELECT COUNT(*), COUNT(p.v) FROM c LEFT JOIN p ON c.v = p.v")
        tried, found = self._rows(sql)[0]
        return int(tried or 0), int(found or 0)


class DuckDBSource(_SqlSource):
    kind = "duckdb"

    @property
    def dialect(self):
        from . import dialect
        return dialect.DuckDB()

    def __init__(self, path: str):
        import duckdb
        if not Path(path).exists():
            raise FileNotFoundError(f"no DuckDB file at {path}")
        self.path = path
        self.con = duckdb.connect(path, read_only=True)

    def _rows(self, sql, params=None):
        return self.con.execute(sql, params or []).fetchall()

    def catalog(self, keep):
        tables, columns = [], []
        for db, schema, table, ttype in self._rows(
                "SELECT table_catalog, table_schema, table_name, table_type FROM information_schema.tables "
                "WHERE table_schema NOT IN ('information_schema', 'pg_catalog') ORDER BY 1, 2, 3"):
            if not keep(schema, table, db):
                continue
            rows = self._rows(f"SELECT COUNT(*) FROM {self._table(db, schema, table)}")[0][0]
            tables.append({"database": db, "schema": schema, "table": table,
                           "table_type": "VIEW" if "VIEW" in ttype.upper() else "BASE TABLE", "rows": int(rows), "bytes": None,
                           "simple_name": table == table.upper(), "deid_done": False})
        want = {(t["database"], t["schema"], t["table"]) for t in tables}
        comments = {}
        try:
            for db, schema, table, col, comment in self._rows(
                    "SELECT database_name, schema_name, table_name, column_name, comment FROM duckdb_columns()"):
                if comment:
                    comments[(db, schema, table, col)] = comment
        except Exception:
            pass
        for db, schema, table, col, pos, dtype, maxlen in self._rows(
                "SELECT table_catalog, table_schema, table_name, column_name, ordinal_position, data_type, "
                "character_maximum_length FROM information_schema.columns ORDER BY 1, 2, 3, 5"):
            if (db, schema, table) in want:
                columns.append({"database": db, "schema": schema, "table": table, "column": col, "position": int(pos),
                                "data_type": family(dtype), "max_length": maxlen,
                                "comment": comments.get((db, schema, table, col)) or (f"type {dtype}" if family(dtype) == OTHER else "")})
        return tables, columns

    def declared_keys(self):
        out = []
        try:
            rows = self._rows("SELECT database_name, schema_name, table_name, constraint_column_names, referenced_table, "
                              "referenced_column_names FROM duckdb_constraints() WHERE constraint_type = 'FOREIGN KEY'")
        except Exception:
            return out
        for db, schema, table, cols, ptable, pcols in rows:
            for c, p in zip(cols or [], pcols or []):
                out.append(((db, schema, table, c), (db, schema, ptable, p)))
        return out

    def views(self, databases=()):
        return [tuple(r) for r in self._rows("SELECT database_name, schema_name, view_name, sql FROM duckdb_views() WHERE NOT internal")]

    def survey(self, say=print):
        rows = self._rows("SELECT table_catalog, table_schema, table_type, COUNT(*) FROM information_schema.tables "
                          "WHERE table_schema NOT IN ('information_schema', 'pg_catalog') GROUP BY 1, 2, 3")
        sizes = {(r[0], r[1]): r[2] for r in self._rows(
            "SELECT database_name, schema_name, SUM(estimated_size) FROM duckdb_tables() GROUP BY 1, 2")}
        out = {}
        for db, schema, ttype, n in rows:
            e = out.setdefault((db, schema), {"database": db, "schema": schema, "tables": 0, "views": 0,
                                              "rows": sizes.get((db, schema)), "bytes": None, "error": None})
            e["views" if "VIEW" in str(ttype).upper() else "tables"] += int(n)
        say(f"{len(out)} schemas")
        return sorted(out.values(), key=lambda e: (e["database"], e["schema"]))

    def test(self):
        n = self._rows("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema NOT IN ('information_schema', 'pg_catalog')")[0][0]
        return f"DuckDB {self.path}: {n} tables"

    def close(self):
        self.con.close()


class SnowflakeSource(_SqlSource):
    """Snowflake through the core connection (Config page settings). Its catalog and profiles come from the Discover
    and Profile steps; here only the declared keys and the value overlap."""
    kind = "snowflake"

    def __init__(self):
        from . import dialect
        self._con = None
        self.dialect = dialect.Snowflake()

    def read_from(self, db, schema, table, work_dir):
        import profiler                      # core: the as-of moment (Time Travel), as the profile read it
        return profiler.table_sql(db, schema, table, work_dir)

    @property
    def cur(self):
        if self._con is None:
            import connection    # core: deidlake.config.apply() ran
            self._con = connection.connect()
            self._cur = self._con.cursor()
        return self._cur

    def discover(self, work_dir, scope=None, databases=None, say=print):
        """the original tool's Discover (INFORMATION_SCHEMA of each database; only the scope's databases)"""
        import discover as core
        if not databases and isinstance(scope, dict) and scope and all("." in k for k in scope):
            databases = sorted({k.rpartition(".")[0] for k in scope})
        tables, columns = core.discover(databases=databases, schemas=scope, work_dir=work_dir)
        say(f"{len(tables)} tables, {len(columns)} columns")
        return tables, columns

    def profile(self, work_dir, scope=None, sample_rows=1_000_000, restart=False, say=print):
        """the original tool's Profile (APPROX_TOP_K, SAMPLE, Time Travel as of)"""
        import profiler
        return profiler.profile(schemas=scope, work_dir=work_dir, sample_rows=sample_rows, restart=restart, say=say)

    def _rows(self, sql, params=None):
        return self.cur.execute(sql, params).fetchall()

    def _value(self, col, numeric):
        return f"TRY_TO_DOUBLE({_q(col)}::VARCHAR)" if numeric else f"TRIM({_q(col)}::VARCHAR)"

    def views(self, databases=()):
        """INFORMATION_SCHEMA.VIEWS of each database: the definition is empty where the role does not own the view"""
        out = []
        for db in databases:
            try:
                out += [tuple(r) for r in self._rows(
                    f"SELECT TABLE_CATALOG, TABLE_SCHEMA, TABLE_NAME, VIEW_DEFINITION FROM {_q(db)}.INFORMATION_SCHEMA.VIEWS "
                    "WHERE TABLE_SCHEMA <> 'INFORMATION_SCHEMA'")]
            except Exception:                                    # noqa: BLE001 a database the role cannot read
                continue
        return out

    def declared_keys(self, databases=()):
        out = []
        for db in databases:
            try:
                self.cur.execute(f"SHOW IMPORTED KEYS IN DATABASE {_q(db)}")
            except Exception:
                continue
            names = [d[0].lower() for d in self.cur.description]
            for r in self.cur.fetchall():
                r = dict(zip(names, r))
                out.append(((r["fk_database_name"], r["fk_schema_name"], r["fk_table_name"], r["fk_column_name"]),
                            (r["pk_database_name"], r["pk_schema_name"], r["pk_table_name"], r["pk_column_name"])))
        return out

    SKIP = ("SNOWFLAKE", "SNOWFLAKE_SAMPLE_DATA")             # Snowflake's own databases

    def survey(self, say=print):
        """every database the role sees, per schema: tables, views, rows and bytes (INFORMATION_SCHEMA: names and
        counts only, no table data)"""
        self.cur.execute("SHOW DATABASES")
        i = [d[0] for d in self.cur.description].index("name")
        dbs = [r[i] for r in self.cur.fetchall() if r[i] not in self.SKIP]
        say(f"{len(dbs)} databases")
        out = []
        for k, db in enumerate(dbs, 1):
            try:
                rows = self._rows(f"""SELECT TABLE_SCHEMA, SUM(IFF(TABLE_TYPE ILIKE '%VIEW%', 0, 1)),
                                         SUM(IFF(TABLE_TYPE ILIKE '%VIEW%', 1, 0)), SUM(ROW_COUNT), SUM(BYTES)
                                  FROM {_q(db)}.INFORMATION_SCHEMA.TABLES
                                  WHERE TABLE_SCHEMA <> 'INFORMATION_SCHEMA' GROUP BY 1""")
                for schema, t, v, n, b in rows:
                    out.append({"database": db, "schema": schema, "tables": int(t or 0), "views": int(v or 0),
                                "rows": int(n) if n is not None else None, "bytes": int(b) if b is not None else None,
                                "error": None})
                say(f"{k}/{len(dbs)} survey {db}: {len(rows)} schemas")
            except Exception as e:                               # noqa: BLE001 (no access to one: go on)
                out.append({"database": db, "schema": None, "tables": 0, "views": 0, "rows": None, "bytes": None,
                            "error": str(e).splitlines()[0][:200]})
                say(f"{k}/{len(dbs)} survey {db}: no access")
        return out

    def test(self):
        r = self._rows("SELECT CURRENT_VERSION(), CURRENT_ROLE(), CURRENT_WAREHOUSE(), "
                       "(SELECT COUNT(*) FROM SNOWFLAKE.INFORMATION_SCHEMA.DATABASES)")[0]
        return f"Snowflake {r[0]}: role {r[1]}, warehouse {r[2] or 'none'}, {r[3]} databases visible"

    def close(self):
        if self._con is not None:
            self._con.close()


class SqlAlchemySource(Source):
    """anything SQLAlchemy reaches; the database is the URL's database (or "DB" when it has none)"""
    kind = "sqlalchemy"

    def __init__(self, url: str):
        import sqlalchemy as sa
        self.sa = sa
        self.engine = sa.create_engine(url)
        self.db = (self.engine.url.database or "DB").rsplit("/", 1)[-1]
        if self.engine.dialect.name == "sqlite":          # a file name: no dot in a database name (DB.SCHEMA keys)
            self.db = Path(self.db).stem or "DB"
        self.meta = {}
        from . import dialect
        self.dialect = dialect.of(self.engine.dialect.name)

    def _rows(self, sql, params=None):
        # text(): a ":" would read as a bind parameter (detector patterns hold some): "\:" keeps it a colon
        with self.engine.connect() as con:
            return con.execute(self.sa.text(sql.replace(":", "\\:"))).fetchall()

    def _table(self, db, schema, table):
        d = self.dialect
        plain = not schema or (self.engine.dialect.name == "sqlite" and schema == "main")
        return ("" if plain else f"{d.q(schema)}.") + d.q(table)

    def _t(self, schema, table):
        key = (schema, table)
        if key not in self.meta:
            self.meta[key] = self.sa.Table(table, self.sa.MetaData(), schema=schema, autoload_with=self.engine)
        return self.meta[key]

    def catalog(self, keep):
        sa = self.sa
        insp = sa.inspect(self.engine)
        tables, columns = [], []
        with self.engine.connect() as con:
            for schema in insp.get_schema_names():
                if schema.lower() in ("information_schema", "pg_catalog", "sys"):
                    continue
                names = [(n, "BASE TABLE") for n in insp.get_table_names(schema=schema)] + \
                        [(n, "VIEW") for n in insp.get_view_names(schema=schema)]
                for table, ttype in names:
                    if not keep(schema, table, self.db):
                        continue
                    rows = con.execute(sa.select(sa.func.count()).select_from(self._t(schema, table))).scalar()
                    tables.append({"database": self.db, "schema": schema, "table": table, "table_type": ttype,
                                   "rows": int(rows or 0), "bytes": None, "simple_name": table == table.upper(), "deid_done": False})
                    for i, c in enumerate(insp.get_columns(table, schema=schema), 1):
                        native = str(c["type"])
                        columns.append({"database": self.db, "schema": schema, "table": table, "column": c["name"], "position": i,
                                        "data_type": family(native), "max_length": getattr(c["type"], "length", None),
                                        "comment": c.get("comment") or (f"type {native}" if family(native) == OTHER else "")})
        return tables, columns

    def declared_keys(self):
        insp, out = self.sa.inspect(self.engine), []
        for schema in insp.get_schema_names():
            for table in insp.get_table_names(schema=schema):
                for fk in insp.get_foreign_keys(table, schema=schema):
                    for c, p in zip(fk["constrained_columns"], fk["referred_columns"]):
                        out.append(((self.db, schema, table, c), (self.db, fk.get("referred_schema") or schema, fk["referred_table"], p)))
        return out

    def views(self, databases=()):
        insp, out = self.sa.inspect(self.engine), []
        for schema in insp.get_schema_names():
            if schema.lower() in ("information_schema", "pg_catalog", "sys"):
                continue
            for v in insp.get_view_names(schema=schema):
                try:
                    sql = insp.get_view_definition(v, schema=schema)
                except Exception:                                # noqa: BLE001 not every dialect or right allows it
                    sql = None
                out.append((self.db, schema, v, sql))
        return out

    def overlap(self, child, parent, n, numeric):
        sa = self.sa
        _, cs, ct, cc = child
        _, ps, pt, pc = parent
        ctab, ptab = self._t(cs, ct), self._t(ps, pt)
        val = (lambda col: sa.cast(col, sa.Float)) if numeric else (lambda col: sa.func.trim(sa.cast(col, sa.String)))
        c = sa.select(val(ctab.c[cc]).label("v")).where(ctab.c[cc].isnot(None)).distinct().limit(int(n)).subquery("c")
        p = sa.select(val(ptab.c[pc]).label("v")).where(ptab.c[pc].isnot(None)).distinct().subquery("p")
        q = sa.select(sa.func.count(), sa.func.count(p.c.v)).select_from(c.outerjoin(p, c.c.v == p.c.v))
        with self.engine.connect() as con:
            tried, found = con.execute(q).one()
        return int(tried or 0), int(found or 0)

    def survey(self, say=print):
        insp, out = self.sa.inspect(self.engine), []
        for schema in insp.get_schema_names():
            if schema.lower() in ("information_schema", "pg_catalog", "sys"):
                continue
            try:
                out.append({"database": self.db, "schema": schema, "tables": len(insp.get_table_names(schema=schema)),
                            "views": len(insp.get_view_names(schema=schema)), "rows": None, "bytes": None, "error": None})
            except Exception as e:                               # noqa: BLE001
                out.append({"database": self.db, "schema": schema, "tables": 0, "views": 0, "rows": None, "bytes": None,
                            "error": str(e).splitlines()[0][:200]})
        say(f"{len(out)} schemas")
        return out

    def test(self):
        with self.engine.connect():
            pass
        schemas = [s for s in self.sa.inspect(self.engine).get_schema_names()
                   if s.lower() not in ("information_schema", "pg_catalog", "sys")]
        return f"{self.engine.dialect.name}, database {self.db}: {len(schemas)} schemas"

    def close(self):
        self.engine.dispose()


def kind_of(cfg: dict) -> str:
    return str((cfg.get("source") or {}).get("kind") or "snowflake").lower()


def open_source(cfg: dict) -> Source:
    s = cfg.get("source") or {}
    kind = kind_of(cfg)
    if kind == "duckdb":
        return DuckDBSource(s["path"])
    if kind == "sqlalchemy":
        path = Path(s["url_file"])
        if not path.exists():
            raise FileNotFoundError(f"no SQLAlchemy URL file at {path}: write the URL there (one line)")
        return SqlAlchemySource(path.read_text().strip())
    if kind == "snowflake":
        return SnowflakeSource()
    raise ValueError(f"source kind {kind!r}: snowflake, duckdb or sqlalchemy")


def describe(cfg: dict) -> dict:
    """what the Config / Understand pages show about the source (never the URL: it holds a password)"""
    s, kind = cfg.get("source") or {}, kind_of(cfg)
    if kind == "duckdb":
        return {"kind": kind, "where": s.get("path"), "ready": bool(s.get("path")) and os.path.exists(s.get("path"))}
    if kind == "sqlalchemy":
        return {"kind": kind, "where": s.get("url_file"), "ready": bool(s.get("url_file")) and os.path.exists(s.get("url_file"))}
    return {"kind": "snowflake", "where": cfg.get("connection"), "ready": os.path.exists(cfg.get("connection") or "")}
