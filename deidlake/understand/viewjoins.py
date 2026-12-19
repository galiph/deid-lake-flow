"""
The joins written in the database's views: a view that says `JOIN B ON A.X = B.Y` tells which column of A points to which
column of B, better than any name. Find relations reads them first and tests their values like any other candidate.

Only the SQL text of the views is read (names and conditions), never their rows. sqlglot parses it in the database's own
dialect. What cannot be tied to a table of the catalog is left out: a join on a subquery or a CTE, an unqualified column,
a table outside the catalog.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp

DIALECTS = {"snowflake": "snowflake", "duckdb": "duckdb", "postgresql": "postgres", "mssql": "tsql", "mysql": "mysql",
            "mariadb": "mysql", "oracle": "oracle", "sqlite": "sqlite", "bigquery": "bigquery", "redshift": "redshift", "ansi": None}


class Catalog:
    """the catalog's tables and columns, looked up without regard to case"""

    def __init__(self, columns: list[dict]):
        self.cols: dict[tuple, dict[str, str]] = {}
        for c in columns:
            t = (c["database"], c["schema"], c["table"])
            self.cols.setdefault(t, {})[c["column"].upper()] = c["column"]
        self.by_name: dict[str, list[tuple]] = {}
        for t in self.cols:
            self.by_name.setdefault(t[2].upper(), []).append(t)

    def table(self, db: str | None, schema: str | None, name: str, view_db: str, view_schema: str) -> tuple | None:
        found = self.by_name.get(name.upper(), [])
        want_db, want_schema = (db or view_db).upper(), (schema or view_schema).upper()
        exact = [t for t in found if t[0].upper() == want_db and t[1].upper() == want_schema]
        if exact:
            return exact[0]
        if not schema:                                       # unqualified: the only table of that name
            return found[0] if len(found) == 1 else None
        same = [t for t in found if t[1].upper() == schema.upper()]
        return same[0] if len(same) == 1 else None

    def column(self, t: tuple, name: str) -> str | None:
        return self.cols.get(t, {}).get(name.upper())


def _own(node: exp.Expression, select: exp.Select) -> bool:
    """is this node part of this SELECT itself (not of a subquery inside it)?"""
    return node.find_ancestor(exp.Select) is select


def _tables_of(select: exp.Select) -> dict[str, exp.Table]:
    """alias (or name) -> table, for the tables this SELECT reads directly (FROM and JOINs, parenthesised or not)"""
    return {(t.alias or t.name).upper(): t for t in select.find_all(exp.Table) if t.name and _own(t, select)}


def _conditions(select: exp.Select) -> list[exp.Expression]:
    """the ON conditions of this SELECT's joins, and its WHERE (old style joins)"""
    out = [j.args["on"] for j in select.find_all(exp.Join) if j.args.get("on") and _own(j, select)]
    if select.args.get("where"):
        out.append(select.args["where"].this)
    return out


def joins(sql: str, view: tuple, cat: Catalog, dialect: str) -> list[tuple[tuple, tuple]]:
    """[(column a, column b)] that the view's SQL sets equal, each (db, schema, table, column) of the catalog"""
    db, schema, _ = view
    try:
        trees = sqlglot.parse(sql, read=DIALECTS.get(dialect))
    except Exception:                                        # noqa: BLE001 SQL this parser does not know: no joins
        return []
    out = []
    for tree in trees:
        if tree is None:
            continue
        for select in tree.find_all(exp.Select):
            names = _tables_of(select)
            if len(names) < 2:
                continue
            for cond in _conditions(select):
                for eq in cond.find_all(exp.EQ):
                    a, b = eq.left, eq.right
                    if not (isinstance(a, exp.Column) and isinstance(b, exp.Column) and a.table and b.table):
                        continue
                    ta, tb = names.get(a.table.upper()), names.get(b.table.upper())
                    if ta is None or tb is None:
                        continue
                    ka = cat.table(ta.catalog or None, ta.db or None, ta.name, db, schema)
                    kb = cat.table(tb.catalog or None, tb.db or None, tb.name, db, schema)
                    if not ka or not kb or ka == kb:
                        continue
                    ca, cb = cat.column(ka, a.name), cat.column(kb, b.name)
                    if ca and cb:
                        out.append((ka + (ca,), kb + (cb,)))
    return out


def read(views: list[tuple], columns: list[dict], dialect: str) -> dict:
    """{"pairs": [{"a", "b", "views": [...]}], "views": n, "readable": n, "parsed": n} from the views' definitions"""
    cat = Catalog(columns)
    pairs: dict[frozenset, dict] = {}
    readable = parsed = 0
    for db, schema, name, sql in views:
        if not sql:
            continue
        readable += 1
        found = joins(sql, (db, schema, name), cat, dialect)
        parsed += bool(found)
        for a, b in found:
            k = frozenset((a, b))
            p = pairs.setdefault(k, {"a": list(a), "b": list(b), "views": []})
            if f"{db}.{schema}.{name}" not in p["views"]:
                p["views"].append(f"{db}.{schema}.{name}")
    return {"pairs": list(pairs.values()), "views": len(views), "readable": readable, "parsed": parsed}
