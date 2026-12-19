"""The Understand page's API: what the Relations step found, the graph read from it, and a person's decisions."""
from __future__ import annotations

from deidlake.understand import graph, source, store

RELATION = ("confirmed", "rejected")
ROLES = ("hub", "event", "detail", "bridge", "lookup", "alone")


def data(cfg: dict) -> dict:
    work, u = cfg["work_dir"], store.settings(cfg)
    rel = store.relations(work)
    dec = store.decisions(work)
    tables, _, profiles = store.catalog(work)
    said = dec.get("relations") or {}
    rels = []
    for r in (rel or {}).get("relations", []):
        rels.append({k: r.get(k) for k in ("id", "child", "parent", "confidence", "evidence", "containment", "tried", "hint_why",
                                           "best", "declared", "child_distinct", "parent_distinct", "error", "untested")}
                    | {"bound": "bound" in r, "said": said.get(r["id"])})
    return {"source": source.describe(cfg), "survey": store.survey(work), "scope": cfg.get("scope") or {}, "catalog": len(tables), "profiled": len({k[:3] for k in profiles}),
            "empty": sum(1 for t in tables if t.get("rows") == 0 and (t["database"], t["schema"], t["table"]) not in {k[:3] for k in profiles}),
            "made": (rel or {}).get("made"), "stats": {k: (rel or {}).get(k) for k in ("pairs", "tested", "skipped", "errors")},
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
        known = {r["id"] for r in (store.relations(work) or {}).get("relations", [])}
        if rid not in known:
            raise ValueError(f"no relation {rid}")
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
    else:
        raise ValueError("action: relation, root, table or column")
    store.save_decisions(work, dec)
    return msg
