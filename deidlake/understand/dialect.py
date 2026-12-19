"""The few words in which databases differ, for the steps that are written once for every database (the profile).

A step builds its SQL from these pieces only; a database's own spelling lives here, one class per database. What a
database cannot do comes back as None, and the step leaves that number empty (unknown) instead of guessing:
    regex_full   SQL Server and SQLite have no regular expressions: no detector counts there
    shape        MySQL and SQLite have no TRANSLATE: no value shapes there

Snowflake is not here: its Discover and Profile are the original tool's (deidlake/core), reached through
source.SnowflakeSource.
"""
from __future__ import annotations

UPPER, LOWER, DIGIT = "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz", "0123456789"
SHAPE_TO = "A" * 26 + "a" * 26 + "9" * 10


class Dialect:
    """ANSI-ish defaults (DuckDB, PostgreSQL)"""
    name = "ansi"

    def q(self, name: str) -> str:
        return '"' + str(name).replace('"', '""') + '"'

    def lit(self, s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    def text(self, e: str) -> str:
        return f"CAST({e} AS VARCHAR)"

    def left(self, e: str, n: int) -> str:
        return f"LEFT({e}, {int(n)})"

    def length(self, e: str) -> str:
        return f"LENGTH({e})"

    def distinct(self, e: str) -> str:
        return f"COUNT(DISTINCT {e})"

    def count_if(self, cond: str) -> str:
        return f"SUM(CASE WHEN {cond} THEN 1 ELSE 0 END)"

    def regex_full(self, e: str, pattern: str) -> str | None:
        return None

    def shape(self, e: str) -> str | None:
        return f"TRANSLATE({self.left(e, 40)}, {self.lit(UPPER + LOWER + DIGIT)}, {self.lit(SHAPE_TO)})"

    def top(self, select: str, n: int) -> str:
        """a SELECT ... ORDER BY ... cut to its first n rows"""
        return f"{select} LIMIT {int(n)}"

    def sample(self, table: str, rows: int | None, n: int) -> tuple[str, bool]:
        """(the FROM part: the table or a sample of about n of its rows, sampled?)"""
        if rows is not None and rows <= n:
            return table, False
        return f"(SELECT * FROM {table} LIMIT {int(n)}) s", True      # no sampling: the first n rows

    @staticmethod
    def pct(rows: int | None, n: int) -> float:
        return 100.0 if not rows else min(100.0, max(0.0001, 100.0 * n / rows))


class DuckDB(Dialect):
    name = "duckdb"

    def distinct(self, e):
        return f"APPROX_COUNT_DISTINCT({e})"

    def regex_full(self, e, pattern):
        return f"REGEXP_FULL_MATCH({e}, {self.lit(pattern)})"

    def sample(self, table, rows, n):
        if rows is not None and rows <= n:
            return table, False
        return f"(SELECT * FROM {table} USING SAMPLE {int(n)} ROWS) s", True


class PostgreSQL(Dialect):
    name = "postgresql"

    def text(self, e):
        return f"CAST({e} AS TEXT)"

    def regex_full(self, e, pattern):
        return f"{e} ~ {self.lit('^(?:' + pattern + ')$')}"

    def sample(self, table, rows, n):
        if rows is not None and rows <= n:
            return table, False
        if rows is None:
            return super().sample(table, rows, n)
        return f"(SELECT * FROM {table} TABLESAMPLE SYSTEM ({self.pct(rows, n):.6f})) s", True


class SQLServer(Dialect):
    name = "mssql"

    def q(self, name):
        return "[" + str(name).replace("]", "]]") + "]"

    def lit(self, s):
        return "N'" + s.replace("'", "''") + "'"

    def text(self, e):
        return f"CAST({e} AS NVARCHAR(MAX))"

    def length(self, e):
        return f"LEN({e})"

    def top(self, select, n):
        return select.replace("SELECT ", f"SELECT TOP {int(n)} ", 1)

    def sample(self, table, rows, n):
        if rows is not None and rows <= n:
            return table, False
        if rows is None:
            return f"(SELECT TOP {int(n)} * FROM {table}) s", True
        return f"(SELECT * FROM {table} TABLESAMPLE ({self.pct(rows, n):.6f} PERCENT)) s", True


class MySQL(Dialect):
    name = "mysql"

    def q(self, name):
        return "`" + str(name).replace("`", "``") + "`"

    def lit(self, s):
        return "'" + s.replace("\\", "\\\\").replace("'", "''") + "'"

    def text(self, e):
        return f"CAST({e} AS CHAR)"

    def length(self, e):
        return f"CHAR_LENGTH({e})"

    def regex_full(self, e, pattern):
        return f"{e} REGEXP {self.lit('^(' + pattern + ')$')}"

    def shape(self, e):
        return None


class Oracle(Dialect):
    name = "oracle"

    def text(self, e):
        return f"TO_CHAR({e})"

    def left(self, e, n):
        return f"SUBSTR({e}, 1, {int(n)})"

    def regex_full(self, e, pattern):
        return f"REGEXP_LIKE({e}, {self.lit('^(' + pattern.replace('(?:', '(') + ')$')})"

    def top(self, select, n):
        return f"{select} FETCH FIRST {int(n)} ROWS ONLY"

    def sample(self, table, rows, n):
        if rows is not None and rows <= n:
            return table, False
        if rows is None:
            return f"(SELECT * FROM {table} FETCH FIRST {int(n)} ROWS ONLY) s", True
        return f"(SELECT * FROM {table} SAMPLE ({self.pct(rows, n):.6f})) s", True


class SQLite(Dialect):
    name = "sqlite"

    def text(self, e):
        return f"CAST({e} AS TEXT)"

    def left(self, e, n):
        return f"SUBSTR({e}, 1, {int(n)})"

    def shape(self, e):
        return None


BY_NAME = {d.name: d for d in (DuckDB, PostgreSQL, SQLServer, MySQL, Oracle, SQLite)}
BY_NAME.update({"mariadb": MySQL, "postgres": PostgreSQL})


class Snowflake(Dialect):
    """Snowflake: its profile is the original tool's; these pieces serve the Rare values and Longest steps"""
    name = "snowflake"

    def text(self, e):
        return f"{e}::VARCHAR"

    def sample(self, table, rows, n):
        import profiler                      # core: the same SAMPLE the profile used (by block on very big tables)
        clause = profiler.sample_clause(rows, n)
        return table + clause, bool(clause)


def of(name: str) -> Dialect:
    """the dialect of a SQLAlchemy dialect name (engine.dialect.name); ANSI defaults for one not known here"""
    return BY_NAME.get((name or "").lower(), Dialect)()
