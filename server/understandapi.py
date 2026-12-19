"""The Understand page's API: what the Relations step found, the graph read from it, and a person's decisions."""
from __future__ import annotations

from deidlake.understand import graph, source, store
from deidlake.understand import relations as R

RELATION = ("confirmed", "rejected")
ROLES = ("hub", "event", "detail", "bridge", "lookup", "alone")


def data(cfg: dict) -> dict:
    work, u = cfg["work_dir"], store.settings(cfg)
    rel = store.relations(work)
    dec = store.decisions(work)
    tables, _, profiles = store.catalog(work)
    said = dec.get("relations") or {}
    rels = []
    for r in store.all_relations(work, dec):
        rels.append({k: r.get(k) for k in ("id", "child", "parent", "confidence", "evidence", "containment", "tried", "hint_why",
                                           "best", "declared", "child_distinct", "parent_distinct", "error", "untested", "added")}
                    | {"bound": "bound" in r, "said": said.get(r["id"]), "audit": R.audit(tuple(r["child"]), tuple(r["parent"]))})
    return {"source": source.describe(cfg), "survey": store.survey(work), "scope": cfg.get("scope") or {}, "catalog": len(tables), "profiled": len({k[:3] for k in profiles}),
            "empty": sum(1 for t in tables if t.get("rows") == 0 and (t["database"], t["schema"], t["table"]) not in {k[:3] for k in profiles}),
            "made": (rel or {}).get("made"), "stats": {k: (rel or {}).get(k) for k in ("pairs", "tested", "skipped", "errors", "views")},
            "relations": rels, "graph": graph.build(work, u) if tables else None, "accept": graph.ACCEPT, "roles": list(ROLES),
            "min_containment": u["min_containment"]}


def act(cfg: dict, body: dict) -> str:
    """{action: relation (id, decision confirmed | rejected | null) | root (which patient | visit, table, column | null)
    | table (table, role, description) | column (table, column, description)}"""
    work = cfg["work_dir"]
    dec = store.decisions(work)
    a = body.get("action")
    if a == "relation":
        rid, d = str(body["id"]), body.get("decision")
        known = {r["id"] for r in store.all_relations(work, dec)}
        if rid not in known:
            raise ValueError(f"no relation {rid}")
        if rid in dec["added"] and d != "confirmed":            # one drawn by hand: taking it back removes it
            dec["added"].pop(rid)
            dec["relations"].pop(rid, None)
            store.save_decisions(work, dec)
            return f"{rid}: removed"
        if d is None:
            dec["relations"].pop(rid, None)
        elif d in RELATION:
            dec["relations"][rid] = d
        else:
            raise ValueError(f"decision: {' or '.join(RELATION)}")
        msg = f"{rid}: {d or 'undecided'}"
    elif a == "root":
        which = body.get("which")
        if which not in ("patient", "visit"):
            raise ValueError("which: patient or visit")
        if body.get("table"):
            dec["roots"][which] = {"table": str(body["table"]), "column": body.get("column"), "why": "chosen"}
            msg = f"{which} root: {body['table']}" + (f".{body['column']}" if body.get("column") else "")
        else:
            dec["roots"].pop(which, None)
            msg = f"{which} root: back to the suggestion"
    elif a == "table":
        t = str(body["table"])
        cur = dec["tables"].setdefault(t, {})
        if "role" in body:
            if body["role"] and body["role"] not in ROLES:
                raise ValueError(f"role: one of {', '.join(ROLES)}")
            cur["role"] = body["role"] or None
        if "description" in body:
            cur["description"] = str(body["description"] or "").strip()[:2000]
        dec["tables"][t] = {k: v for k, v in cur.items() if v}
        msg = f"{t}: saved"
    elif a == "column":
        k = f"{body['table']}.{body['column']}"
        text = str(body.get("description") or "").strip()[:2000]
        if text:
            dec["columns"][k] = {"description": text}
        else:
            dec["columns"].pop(k, None)
        msg = f"{k}: saved"
    elif a == "add":
        child, parent = [str(x) for x in body["child"]], [str(x) for x in body["parent"]]
        if len(child) != 4 or len(parent) != 4 or child[:3] == parent[:3]:
            raise ValueError("add: child and parent are [db, schema, table, column] of two tables")
        from deidlake.understand import relations as R
        rid = R.rid(child, parent)
        tried, found = body.get("tried"), body.get("found")
        c = round(found / tried, 4) if tried else None
        dec["added"][rid] = {"id": rid, "child": child, "parent": parent, "added": True, "hint": 0, "hint_why": "drawn by hand",
                             "tried": tried, "containment": c, "confidence": 1.0,
                             "evidence": ["added"] + (["values"] if c is not None and c >= store.settings(cfg)["min_containment"] else []),
                             "child_distinct": None, "parent_distinct": None, "numeric": bool(body.get("numeric"))}
        dec["relations"][rid] = "confirmed"
        msg = f"{rid}: added" + (f" ({c:.0%} of the values found)" if c is not None else "")
    else:
        raise ValueError("action: relation, root, table, column or add")
    store.save_decisions(work, dec)
    return msg


def budget(cfg: dict) -> dict:
    """what to put in Find relations' "value overlap tests at most": the default, and what the last run left waiting"""
    u = store.settings(cfg)
    rel = store.relations(cfg["work_dir"]) or {}
    out = {"placeholder": f"{u['max_pairs']} (config.yaml understand.max_pairs)", "text": "", "actions": []}
    if not rel.get("made"):
        out["text"] = f"No run yet. Each value test takes a moment in the database; the strongest hints go first."
        return out
    new, known, waiting = rel.get("new_tests", rel.get("tested") or 0), rel.get("known", 0), rel.get("skipped") or 0
    secs = rel.get("seconds")
    if secs is None:                  # a run from before the time was kept: the last finished Relations job's length
        try:
            from . import jobinfo
            secs = next((j["duration"] for j in jobinfo.all_summaries(cfg, "relations", 20) if j["status"] == "done"), None)
        except Exception:             # noqa: BLE001
            secs = None
    each = secs / new if secs and new else None
    t = f"Last run ({rel['made']}): {new:,} new value tests" + (f" in {_dur(secs)}" if secs else "")
    t += f", {known:,} from earlier runs" if known else ""
    if waiting:
        kinds = rel.get("waiting") or {}
        why = {"view": "joined in a view", "name": "names agree", "weak name": "names partly agree",
               "values only": "only the counts fit, no name hint: mostly code columns, rarely a relation"}
        t += f". {waiting:,} pairs wait for a test, the strongest hints first"
        if kinds:
            t += ": " + "; ".join(f"{v:,} {why[k]}" for k, v in kinds.items() if v)
        about = f" (about {_dur(waiting * each)})" if each else ""
        out["actions"] = [{"label": f"Test all {waiting:,} waiting{about}", "params": {"max_pairs": waiting + 100}}]
        strong = (kinds.get("view") or 0) + (kinds.get("name") or 0) + (kinds.get("weak name") or 0)
        if kinds and 0 < strong < waiting:
            out["actions"].insert(0, {"label": f"Test the {strong:,} with a name or view hint"
                                      + (f" (about {_dur(strong * each)})" if each else ""), "params": {"max_pairs": strong}})
    else:
        t += ". Every candidate pair is measured: a new run asks only pairs new since then (new tables, new profiles)"
    out["text"] = t + "."
    return out


def _dur(s: float) -> str:
    return f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min" if s < 5400 else f"{s / 3600:.1f} h"


def columns(cfg: dict, tables: list[str]) -> dict:
    """{table: [{column, data_type, distinct, non_null, key, linked}]} of some tables: names and counts only"""
    work, u = cfg["work_dir"], store.settings(cfg)
    from deidlake.understand import relations as R
    _, cols, profiles = store.catalog(work)
    want = set(tables)
    linked = set()
    for r in store.all_relations(work):
        linked.add(tuple(r["child"])); linked.add(tuple(r["parent"]))
    suffix = set(u["words"]["key_suffix"])
    out: dict[str, list] = {t: [] for t in tables}
    for c in sorted(cols, key=lambda c: c["position"]):
        t = store.tkey(c["database"], c["schema"], c["table"])
        if t not in want:
            continue
        k = (c["database"], c["schema"], c["table"], c["column"])
        p = profiles.get(k) or {}
        ts = R.tokens(c["column"])
        out[t].append({"column": c["column"], "data_type": c["data_type"], "distinct": p.get("distinct"), "non_null": p.get("non_null"),
                       "key": bool(ts) and ts[-1] in suffix, "linked": k in linked})
    return out


def overlap(cfg: dict, child: list, parent: list) -> dict:
    """how many of the child column's values the parent column holds, counted in the database (counts only)"""
    work, u = cfg["work_dir"], store.settings(cfg)
    from deidlake.understand import relations as R
    _, cols, profiles = store.catalog(work)
    meta = {(c["database"], c["schema"], c["table"], c["column"]): c for c in cols}
    ck, pk = tuple(map(str, child)), tuple(map(str, parent))
    if ck not in meta or pk not in meta:
        raise ValueError("overlap: a column not in the catalog")
    numeric = R._numeric(meta[ck], profiles.get(ck) or {}) and R._numeric(meta[pk], profiles.get(pk) or {})
    src = source.open_source(cfg)
    try:
        tried, found = src.overlap(ck, pk, u["overlap_values"], numeric)
    finally:
        src.close()
    return {"tried": tried, "found": found, "containment": round(found / tried, 4) if tried else None, "numeric": numeric,
            "enough": bool(tried) and found / tried >= u["min_containment"], "min_containment": u["min_containment"]}
