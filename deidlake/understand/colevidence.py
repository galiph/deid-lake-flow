"""What the relations say about each column, for Classify: what a column points to, or what points to it.

    patient   it points to the patient root's key, or it is that key: an identifier of a patient (PHI)
    visit     the same for the visit root: an identifier of a visit (PHI)
    lookup    it points to a code list (a table of role lookup): a code, not PHI
    staff     a relation that says who made or changed the row (CREATED_BY_USER -> a user table): a staff column,
              which a person confirms
    person    it points to a table about people that is not the patient root (staff, contacts, guarantors): a person decides
    key       it points to the key of another table, or it is a key others point to: the identifier of a row

The relations in use are the ones graph.accepted takes (confirmed, or the best parent with enough confidence; audit ones
too here). The roots are the ones a person chose on the Understand page, else its suggestion. Names only, no values.
"""
from __future__ import annotations

from . import graph, store
from . import relations as R


def _is_root(root: dict, col: tuple) -> bool:
    """the root's key column, or the same table and key in another schema (a copy of the root)"""
    t, c = root.get("table"), root.get("column")
    return bool(t and c) and col[3] == c and (store.tkey(*col[:3]) == t or col[2] == t.split(".", 2)[2])


def for_classify(cfg: dict) -> dict:
    """{(database, schema, table, column): {"kind", "why"}}; {} when Find relations has not run"""
    work = cfg["work_dir"]
    if not (store.relations(work) or store.decisions(work).get("added")):
        return {}
    u = store.settings(cfg)
    g = graph.build(work, u)
    info = {x["key"]: x for x in g["tables"]}
    roots = {w: ((g["roots"][w] or {}).get("current") or {}) for w in ("patient", "visit")}
    dec = store.decisions(work)
    rels = sorted(graph.accepted(store.all_relations(work, dec), dec, audit=True), key=lambda r: -r["confidence"])
    out: dict = {}

    def name(x):
        return f"{x[2]}.{x[3]}"

    for r in rels:
        child, parent = tuple(r["child"]), tuple(r["parent"])
        if child in out:                                    # the best relation of the column only
            continue
        pt = store.tkey(*parent[:3])
        p = info.get(pt) or {}
        if R.audit(child, parent):
            kind, why = "staff", f"says who made or changed the row: points to {name(parent)}"
        elif _is_root(roots["patient"], parent):
            kind, why = "patient", f"points to the patient key {name(parent)}"
        elif _is_root(roots["visit"], parent):
            kind, why = "visit", f"points to the visit key {name(parent)}"
        elif p.get("role") == "lookup":
            kind, why = "lookup", f"points to {name(parent)}, a code list"
        elif len(p.get("person") or []) >= 2:
            kind, why = "person", f"points to {name(parent)}, a table about people that is not the patient root"
        else:
            kind, why = "key", f"points to the key {name(parent)}"
        out[child] = {"kind": kind, "why": why}
    # the keys others point to: the patient and visit keys, and keys of tables that are not code lists
    for w in ("patient", "visit"):
        t, c = roots[w].get("table"), roots[w].get("column")
        if t and c:
            db, schema, table = t.split(".", 2)
            out[(db, schema, table, c)] = {"kind": w, "why": f"the {w} key (the root of the relations)"}
    for r in rels:
        parent = tuple(r["parent"])
        p = info.get(store.tkey(*parent[:3])) or {}
        if parent not in out and p.get("role") != "lookup" and not R.audit(tuple(r["child"]), parent):
            out[parent] = {"kind": "key", "why": f"the key of {parent[2]}: other tables point to it"}
    return out
