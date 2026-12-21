"""A column that points to a twin of the root (the same rows in another table) points to the root."""
from deidlake.understand import colevidence as CE

ROOT = {"table": "MY_DB.MY_SCHEMA.VISIT", "column": "VISIT_ID", "twins": ["MY_DB.MY_SCHEMA.VISIT_BILLING"]}


def test_root_copy_and_twin():
    assert CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "VISIT", "VISIT_ID"))
    assert CE._is_root(ROOT, ("MY_DB", "OTHER_SCHEMA", "VISIT", "VISIT_ID"))
    assert CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "VISIT_BILLING", "VISIT_ID"))
    assert not CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "VISIT_BILLING", "BILL_ID"))
    assert not CE._is_root(ROOT, ("MY_DB", "MY_SCHEMA", "PROCEDURE", "VISIT_ID"))


def test_twins_fold_into_one_suggestion(monkeypatch):
    from deidlake.understand import graph, store

    T = lambda t, rows: {"database": "MY_DB", "schema": "MY_SCHEMA", "table": t, "rows": rows}
    C = lambda t, c, ty="NUMBER": {"database": "MY_DB", "schema": "MY_SCHEMA", "table": t, "column": c, "data_type": ty}
    tables = [T("PERSON", 20000), T("VISIT", 50000), T("VISIT_BILLING", 50000), T("LAB", 90000), T("NOTE", 70000)]    # PERSON over 10,000 rows: not a lookup
    columns = [C("PERSON", "PERSON_ID"), C("PERSON", "FIRST_NAME", "TEXT"), C("PERSON", "LAST_NAME", "TEXT"),
               C("VISIT", "VISIT_ID"), C("VISIT", "PERSON_ID"), C("VISIT", "VISIT_DATE", "DATE"), C("VISIT", "CHECKIN_DATE", "DATE"),
               C("VISIT_BILLING", "VISIT_ID"), C("VISIT_BILLING", "PERSON_ID"), C("VISIT_BILLING", "BILL_DATE", "DATE"),
               C("LAB", "VISIT_ID"), C("NOTE", "VISIT_ID")]

    def rel(child, parent):
        c, p = ("MY_DB", "MY_SCHEMA") + child, ("MY_DB", "MY_SCHEMA") + parent
        return {"id": f"{'.'.join(c)} > {'.'.join(p)}", "child": list(c), "parent": list(p), "confidence": 1.0, "best": True}
    rels = [rel(("VISIT", "PERSON_ID"), ("PERSON", "PERSON_ID")), rel(("VISIT_BILLING", "PERSON_ID"), ("PERSON", "PERSON_ID")),
            rel(("VISIT", "VISIT_ID"), ("VISIT_BILLING", "VISIT_ID")), rel(("VISIT_BILLING", "VISIT_ID"), ("VISIT", "VISIT_ID")),
            rel(("LAB", "VISIT_ID"), ("VISIT_BILLING", "VISIT_ID")), rel(("NOTE", "VISIT_ID"), ("VISIT_BILLING", "VISIT_ID"))]
    monkeypatch.setattr(store, "catalog", lambda w: (tables, columns, {}))
    monkeypatch.setattr(store, "decisions", lambda w: {"relations": {}, "roots": {}, "tables": {}, "columns": {}, "added": {}})
    monkeypatch.setattr(store, "all_relations", lambda w, d=None: rels)
    monkeypatch.setattr(graph, "proposals", lambda w: {})
    g = graph.build("unused", {"words": store.DEFAULTS["words"]})
    v = g["roots"]["visit"]
    assert g["roots"]["patient"]["current"]["table"] == "MY_DB.MY_SCHEMA.PERSON"
    assert v["current"]["table"] == "MY_DB.MY_SCHEMA.VISIT"            # the one with more dates
    assert v["twins"] == ["MY_DB.MY_SCHEMA.VISIT_BILLING"]
    assert all(s["table"] != "MY_DB.MY_SCHEMA.VISIT_BILLING" for s in v["suggested"])
