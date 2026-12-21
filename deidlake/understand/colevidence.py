"""What the relations say about each column, for Classify: what a column points to, or what points to it.

    patient   it points to the patient root's key, or it is that key: an identifier of a patient (PHI)
    visit     the same for the visit root: an identifier of a visit (PHI)
    lookup    it points to a code list (role lookup, or a table that points nowhere with at most CODE_ROWS keys): a code
    staff     a relation that says who made or changed the row (CREATED_BY_USER -> a user table): a staff column,
              which a person confirms
    person    it points to a table about people that is not the patient root (staff, contacts, guarantors): a person decides
    key       it points to the key of another table, or it is a key others point to: only said in the reason

The relations in use are the ones graph.accepted takes (confirmed, or the best parent with enough confidence; audit ones
too here). The roots are the ones a person chose on the Understand page, else its suggestion. Names only, no values.
"""
from __future__ import annotations

from . import graph, store
from . import relations as R


CODE_ROWS = 1000      # a table pointed to, pointing nowhere, with at most this many distinct keys: a code list


def _code_table(p: dict, r: dict) -> bool:
    """the parent is a code list: the Understand page says lookup, or it points nowhere and has few keys"""
    if p.get("role") == "lookup":
        return True
    return not p.get("out") and 0 < (r.get("parent_distinct") or 0) <= CODE_ROWS


def _code_why(p: dict, r: dict) -> str:
    return "role lookup" if p.get("role") == "lookup" else f"{r.get('parent_distinct')} keys, points nowhere"


def _is_root(root: dict, col: tuple) -> bool:
    """the root's key column, the same table and key in another schema (a copy of the root), or the key of a twin
    of the root (the same rows in another table, graph.build)"""
    t, c = root.get("table"), root.get("column")
    if not (t and c) or col[3] != c:
        return False
    k = store.tkey(*col[:3])
    return k == t or col[2] == t.split(".", 2)[2] or k in root.get("twins", [])


def for_classify(cfg: dict) -> dict:
    """{(database, schema, table, column): {"kind", "why"}}; {} when Find relations has not run"""
    work = cfg["work_dir"]
    if not (store.relations(work) or store.decisions(work).get("added")):
        return {}
    u = store.settings(cfg)
    g = graph.build(work, u)
    info = {x["key"]: x for x in g["tables"]}
    roots = {w: dict((g["roots"][w] or {}).get("current") or {}, twins=(g["roots"][w] or {}).get("twins") or [])
             for w in ("patient", "visit")}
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
        elif len(p.get("person") or []) >= 2:
            kind, why = "person", f"points to {name(parent)}, a table about people that is not the patient root"
        elif _code_table(p, r):
            kind, why = "lookup", f"points to {name(parent)}, a code list ({_code_why(p, r)})"
        else:
            kind, why = "key", f"points to the key {name(parent)}"
        out[child] = {"kind": kind, "why": why, "hint": r.get("hint") or 0}
    # the keys others point to: the patient and visit keys, and keys of tables that are not code lists
    for w in ("patient", "visit"):
        t, c = roots[w].get("table"), roots[w].get("column")
        if t and c:
            db, schema, table = t.split(".", 2)
            out[(db, schema, table, c)] = {"kind": w, "why": f"the {w} key (the root of the relations)", "hint": 3}
    for r in rels:
        parent = tuple(r["parent"])
        p = info.get(store.tkey(*parent[:3])) or {}
        if parent not in out and p.get("role") != "lookup" and not R.audit(tuple(r["child"]), parent):
            out[parent] = {"kind": "key", "why": f"the key of {parent[2]}: other tables point to it"}
    global SUMMARY
    SUMMARY = _summary(g, roots, rels)
    return out


SUMMARY = ""    # the roots and what points to them, counts only (no names): the classify log prints it


def _summary(g: dict, roots: dict, rels: list) -> str:
    parts = []
    for w in ("patient", "visit"):
        t, c = roots[w].get("table"), roots[w].get("column")
        if not t:
            parts.append(f"{w}: none")
            continue
        group = {t, *roots[w].get("twins", [])}
        to = [r for r in rels if store.tkey(*r["parent"][:3]) in group and store.tkey(*r["child"][:3]) not in group
              and not R.audit(tuple(r["child"]), tuple(r["parent"]))]
        key = sum(r["parent"][3] == c for r in to)
        said = "chosen" if (g["roots"][w] or {}).get("chosen") else "suggested"
        parts.append(f"{w} ({said}, +{len(group) - 1} twin{'s' if len(group) != 2 else ''}): {len(to)} columns point to it "
                     f"(to its key: {key}, to other columns: {len(to) - key})")
    return "roots: " + "; ".join(parts)
