"""Which column points to which, for a database nobody has explained.

A relation child (table, column) -> parent (table, column) means: the child's values are values of the parent, and the
parent column is a key (its values are unique). Evidence, strongest first:

    declared    the database declares the foreign key
    values      the database compares the two columns: of up to `overlap_values` distinct child values, the share
                the parent holds (containment); only the two counts come back
    name        the names agree (the same column name, or <TABLE>_ID -> TABLE.ID, ...): a hint only. It orders the
                value tests (the budget `max_pairs` goes to hinted pairs first) and adds a little to the confidence;
                a hinted pair whose values do not match is kept and shown, because then the name misleads

Candidate pairs come from the profiles: the parent must look like a key (non-null values, almost all distinct, a
number or a short text without spaces), the child must have enough distinct values (a short code list matches by
chance) and no more distinct values than the parent, of a type that can hold the same values.
"""
from __future__ import annotations

import math
import re
import time

from . import store

KEYABLE = ("NUMBER", "TEXT")


def tokens(name: str) -> list[str]:
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    return [t for t in re.split(r"[^A-Za-z0-9]+", name.upper()) if t]


AUDIT_ACT = {"CREATED", "CREATE", "CREATOR", "MODIFIED", "MODIFY", "MODIFIER", "UPDATED", "UPDATE", "UPDATER", "CHANGED",
             "CHANGE", "ENTERED", "ENTRY", "INSERTED", "INSERT", "DELETED", "DELETE", "EDITED", "EDIT", "OWNER", "AUDIT", "LOGGED"}
AUDIT_WHO = {"USER", "USERNAME", "USR", "BY", "LOGIN", "OPERATOR", "CREATOR", "MODIFIER", "UPDATER"}
ACCOUNT = {("USERNAME",), ("USER", "NAME"), ("LOGIN",), ("LOGIN", "ID"), ("LOGIN", "NAME"), ("USER", "LOGIN")}


def audit(child: tuple, parent: tuple) -> bool:
    """a relation that says who made or changed the row (staff accounts), not what the row is about:
    CREATED_BY, ROW_MODIFIED_USERNAME -> any key, or any column -> a USERNAME / LOGIN key"""
    c = set(tokens(child[3]))
    return bool((c & AUDIT_ACT and c & AUDIT_WHO) or tuple(tokens(parent[3])) in ACCOUNT)


def _singular(t: str) -> str:
    return t[:-3] + "Y" if t.endswith("IES") and len(t) > 4 else t[:-1] if t.endswith("S") and not t.endswith("SS") and len(t) > 3 else t


def stem(column: str, suffixes) -> list[str]:
    """the column name without its key suffix: PATIENT_ID -> [PATIENT], ID -> []"""
    ts = tokens(column)
    while ts and ts[-1] in suffixes:
        ts = ts[:-1]
    return [_singular(t) for t in ts]


def hint(child: tuple, parent: tuple, suffixes) -> tuple[int, str]:
    """(0..3, why) how much the names say the child column points to the parent column"""
    _, _, ct, cc = child
    _, _, pt, pc = parent
    cs, ps = stem(cc, suffixes), stem(pc, suffixes)
    table = [_singular(t) for t in tokens(pt)]
    if cc.upper() == pc.upper() and ps:
        return 3, "same column name"
    if not ps and cs and cs == table[-len(cs):]:
        return 3, f"{cc} names the table {pt}"
    if cs and ps and cs[-len(ps):] == ps:
        return 2, "the names end alike"
    return 0, ""


def _share(p, k):
    return (p.get(k) or 0) / max(p.get("non_null") or 0, 1)


def _keyish(p, c, u, child=False) -> bool:
    if c["data_type"] not in KEYABLE or not p or p.get("non_null") is None:
        return False
    if (p.get("non_null") or 0) < u["min_values"] or (p.get("distinct") or 0) < u["min_distinct"]:
        return False
    if c["data_type"] == "TEXT" and ((p.get("len_avg") or 0) > 64 or _share(p, "n_space") > 0.05):
        return False
    return child or (p.get("distinct") or 0) / max(p["non_null"], 1) >= u["unique"]


def _numeric(c, p) -> bool:
    return c["data_type"] == "NUMBER" or (c["data_type"] == "TEXT" and _share(p, "n_number") >= 0.95)


def _more(child_p, parent_p) -> bool:
    """the child has more distinct values than the parent: it cannot be contained in it"""
    return (child_p.get("distinct") or 0) > (parent_p.get("distinct") or 0) * 1.1 + 10


def _fits(child_c, child_p, parent_c, parent_p) -> bool:
    if child_c["data_type"] != parent_c["data_type"]:
        return _numeric(child_c, child_p) and _numeric(parent_c, parent_p)
    if child_c["data_type"] == "TEXT":
        lo, hi = max(child_p.get("len_min") or 0, parent_p.get("len_min") or 0), min(child_p.get("len_max") or 0, parent_p.get("len_max") or 0)
        return lo <= hi
    return True


def candidates(columns: list[dict], profiles: dict, u: dict) -> list[dict]:
    """the pairs worth a value test, hinted ones first, then by how close their distinct counts are"""
    suffixes = set(w.upper() for w in u["words"]["key_suffix"])
    cols = [(c, profiles.get((c["database"], c["schema"], c["table"], c["column"]))) for c in columns]
    keys = [(c, p) for c, p in cols if _keyish(p, c, u)]
    kids = [(c, p) for c, p in cols if _keyish(p, c, u, child=True)]
    out = []
    for cc, cp in kids:
        child = (cc["database"], cc["schema"], cc["table"], cc["column"])
        for pc, pp in keys:
            parent = (pc["database"], pc["schema"], pc["table"], pc["column"])
            if child == parent or not _fits(cc, cp, pc, pp):
                continue
            h, why = hint(child, parent, suffixes)
            if _more(cp, pp):
                if h == 3:    # the names say so, the counts say no: kept to show that the name misleads
                    out.append({"child": child, "parent": parent, "hint": h, "hint_why": why, "ratio": 99, "numeric": False,
                                "child_distinct": cp.get("distinct") or 0, "parent_distinct": pp.get("distinct") or 0,
                                "bound": round((pp.get("distinct") or 0) / max(cp.get("distinct") or 1, 1), 4)})
                continue
            if child[:3] == parent[:3] and h < 2:
                continue    # inside one table only a named self reference (PARENT_X_ID -> X_ID)
            ratio = abs(math.log((cp.get("distinct") or 1) / max(pp.get("distinct") or 1, 1)))
            out.append({"child": child, "parent": parent, "hint": h, "hint_why": why, "ratio": ratio,
                        "numeric": _numeric(cc, cp) and _numeric(pc, pp),
                        "child_distinct": cp.get("distinct") or 0, "parent_distinct": pp.get("distinct") or 0})
    out.sort(key=lambda x: (-x["hint"], x["ratio"]))
    return out


def confidence(r: dict, u: dict) -> float:
    if r.get("declared"):
        return 1.0
    c = r.get("containment")
    if c is None:
        return round(0.15 * r["hint"], 2)    # names only: at most 0.45
    if c < u["min_containment"]:
        return 0.0
    size = min(1.0, math.log10(max(r["child_distinct"], 1)) / 3)    # 1000 distinct values tried: chance is out
    return round(min(1.0, c * (0.55 + 0.45 * size) + 0.1 * r["hint"]), 2)


def rid(child, parent) -> str:
    return ".".join(child) + " > " + ".".join(parent)


def from_views(view_pairs, columns, profiles) -> list[dict]:
    """the column pairs the views join on, as candidates: the more unique side is the key (the parent)"""
    meta = {(c["database"], c["schema"], c["table"], c["column"]): c for c in columns}
    out = []
    for vp in view_pairs:
        a, b = tuple(vp["a"]), tuple(vp["b"])
        if a not in meta or b not in meta:
            continue
        pa, pb = profiles.get(a) or {}, profiles.get(b) or {}
        unique = lambda p: (p.get("distinct") or 0) / max(p.get("non_null") or 1, 1)    # noqa: E731
        child, parent = (a, b) if (unique(pb), pb.get("distinct") or 0) >= (unique(pa), pa.get("distinct") or 0) else (b, a)
        pc, pp = profiles.get(child) or {}, profiles.get(parent) or {}
        views = vp["views"]
        out.append({"child": child, "parent": parent, "hint": 3, "ratio": 0, "views": views,
                    "hint_why": f"joined in view {views[0].split('.')[-1]}" + (f" (+{len(views) - 1})" if len(views) > 1 else ""),
                    "numeric": _numeric(meta[child], pc) and _numeric(meta[parent], pp),
                    "child_distinct": pc.get("distinct") or 0, "parent_distinct": pp.get("distinct") or 0})
    return out


def cache_key(p: dict, n: int) -> str:
    return f"{rid(p['child'], p['parent'])}|{int(n)}|{'n' if p['numeric'] else 't'}"


def _seed(work_dir: str, n: int) -> dict:
    """a cache from the last relations.json, for the runs made before the cache existed: its tested relations"""
    out = {}
    for r in (store.relations(work_dir) or {}).get("relations", []):
        if r.get("tried") and r.get("containment") is not None and not r.get("error"):
            out[cache_key(dict(r, numeric=bool(r.get("numeric"))), n)] = {"tried": r["tried"], "hit": round(r["containment"] * r["tried"])}
    return out


def find(source, work_dir: str, u: dict, declared=(), view_pairs=(), again=False, say=print) -> dict:
    """the relations of the catalog in the work dir: {"relations": [...], "tested": n, "pairs": n, ...}"""
    tables, columns, profiles = store.catalog(work_dir)
    profiled = {k[:3] for k in profiles}
    if not profiled:
        raise SystemExit("failed: no profiles yet: run Profile first (the relations need its counts of distinct values)")
    if len(profiled) < len(tables):
        say(f"note: {len(profiled)} of {len(tables)} tables have a profile; the others take no part")
    pairs = candidates(columns, profiles, u)
    seen = {rid(p["child"], p["parent"]): p for p in pairs}
    viewed = from_views(view_pairs, columns, profiles)
    for v in viewed:                     # a view's join: tested first, its name hint the strongest
        k = rid(v["child"], v["parent"])
        if k in seen:
            seen[k].update(hint=3, hint_why=v["hint_why"], views=v["views"], ratio=0)
            seen[k].pop("bound", None)
        else:
            pairs.append(v)
    pairs.sort(key=lambda x: (not x.get("views"), -x["hint"], x["ratio"]))
    if viewed:
        say(f"{len(viewed)} column pairs joined in views")
    found = {}
    for child, parent in declared:
        child, parent = tuple(child), tuple(parent)
        found[rid(child, parent)] = {"child": child, "parent": parent, "declared": True, "hint": 3, "hint_why": "declared",
                                     "containment": None, "tried": None, "numeric": False, "child_distinct": 0, "parent_distinct": 0}
    for p in pairs:    # more distinct values than the key: no test needed, at most this share can match
        if "bound" in p and rid(p["child"], p["parent"]) not in found:
            found[rid(p["child"], p["parent"])] = dict(p, containment=p["bound"], tried=None)
    pairs = [p for p in pairs if "bound" not in p]
    n = u["overlap_values"]
    cache = {} if again else (store.overlap_cache(work_dir) or _seed(work_dir, n))
    if again:
        say("again: every pair is tested anew")
    open_ = [p for p in pairs if rid(p["child"], p["parent"]) not in found]
    known = [p for p in open_ if cache_key(p, n) in cache]
    todo = [p for p in open_ if cache_key(p, n) not in cache][:u["max_pairs"]]
    skipped = max(0, len(open_) - len(known) - len(todo))
    if known:
        say(f"{len(known)} pairs tested by an earlier run: not asked again")

    def keep(p):
        if (p.get("containment") or 0) >= u["min_containment"] or p["hint"] >= 2:
            found[rid(p["child"], p["parent"])] = p

    for p in known:
        c = cache[cache_key(p, n)]
        p.update(tried=c["tried"], containment=round(c["hit"] / c["tried"], 4) if c["tried"] else None)
        keep(p)
    t0, errors = time.time(), 0
    for i, p in enumerate(todo, 1):
        if i == 1 or i % 25 == 0 or i == len(todo):
            print(f"{i}/{len(todo)} overlap", flush=True)
            if i > 1:
                store.save_overlap_cache(work_dir, cache)    # a stopped run keeps what it measured
        try:
            tried, hit = source.overlap(p["child"], p["parent"], n, p["numeric"])
            p.update(tried=tried, containment=round(hit / tried, 4) if tried else None)
            cache[cache_key(p, n)] = {"tried": int(tried), "hit": int(hit)}
        except Exception as e:
            errors += 1
            p.update(tried=None, containment=None, error=str(e)[:200])
        keep(p)
    store.save_overlap_cache(work_dir, cache)
    measured = {id(p) for p in known + todo}
    waiting = {"view": 0, "name": 0, "weak name": 0, "values only": 0}    # what the budget left for the next run
    for p in open_:
        if id(p) not in measured:
            waiting["view" if p.get("views") else "name" if p["hint"] >= 2 else "weak name" if p["hint"] else "values only"] += 1
    for p in (p for p in open_ if id(p) not in measured):
        if p["hint"] >= 3 and rid(p["child"], p["parent"]) not in found:
            found[rid(p["child"], p["parent"])] = dict(p, containment=None, tried=None, untested=True)
    rels = []
    for k, r in found.items():
        r = dict(r, id=k, child=list(r["child"]), parent=list(r["parent"]))
        r["confidence"] = confidence(r, u)
        r["evidence"] = (["declared"] if r.get("declared") else []) + \
                        (["view"] if r.get("views") else []) + \
                        (["values"] if (r.get("containment") or 0) >= u["min_containment"] else []) + \
                        (["name"] if r["hint"] and not r.get("views") else [])
        if r.get("containment") is not None and r["containment"] < u["min_containment"]:
            r["evidence"].append("values differ")
        rels.append(r)
    best = {}
    for r in rels:    # one child column, several parents: the best one is the relation, the others alternatives
        c = tuple(r["child"])
        if r["confidence"] > best.get(c, (None, -1))[1]:
            best[c] = (r["id"], r["confidence"])
    for r in rels:
        r["best"] = best[tuple(r["child"])][0] == r["id"] and r["confidence"] > 0
    rels.sort(key=lambda r: (-r["confidence"], r["id"]))
    say(f"{len(pairs)} candidate pairs, {len(todo)} new value tests in {time.time() - t0:.0f}s, {len(known)} from earlier runs"
        + (f", {skipped} over the budget ({', '.join(f'{v} {k}' for k, v in waiting.items() if v)})" if skipped else "")
        + (f", {errors} failed" if errors else "")
        + f"; {sum(r['best'] for r in rels)} relations")
    return {"relations": rels, "pairs": len(pairs), "tested": len(todo) + len(known), "new_tests": len(todo), "known": len(known),
            "skipped": skipped, "waiting": waiting, "errors": errors, "seconds": round(time.time() - t0, 1), "budget": u["max_pairs"]}
