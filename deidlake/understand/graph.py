"""What the relations say about the tables: read again on every request, so a person's decision shows at once.

A relation counts (an edge child table -> parent table) when a person confirmed it, or when nobody rejected it and it is
the best parent of its column with a confidence of at least ACCEPT.

    role      lookup   pointed to, points nowhere, few columns and rows: a code list
              hub      pointed to by two tables or more: a thing the database is about
              bridge   points to two tables or more and holds little else
              event    points somewhere and has a date: something that happened to a thing
              detail   points somewhere, no date
              alone    no relation found (yet)
    reach     how many tables reach it through relations (a hub of hubs reaches far)
    audit     relations that say who made or changed a row (CREATED_BY, ..._MODIFIED_USERNAME -> a user table) do not
              count for the roles, the roots or the tree unless a person confirmed them: they would make the staff
              table the biggest hub
    person    how much it looks like it describes a person: columns classify (or the profile, or the name) sees as a
              name, phone, e-mail, address, birth date
    roots     the patient root: the table that describes a person, reached by the most tables; its key is the column
              most relations point to. The visit root: a table that points to the patient root and that many tables
              point to, with a date. Suggestions only, until a person sets them. A root's twins: tables with its rows
              that point to it both ways (a visit and its billing part): the same thing in two tables.
    tree      every table by its distance from the patient root (level 1 holds the patient key, ...)
"""
from __future__ import annotations

from collections import defaultdict, deque

from . import relations as R
from . import store

ACCEPT = 0.6
# before Classify ran: column names that describe a person, read as whole words. NAME alone does not (a department has
# one too), nor LAST or FIRST alone (LAST_AUDIT_DATE, FIRST_VISIT): they count next to NAME / NM only. A date column
# counts only for a birth (a created or modified date is about the row, not the person).
PERSON_WORDS = {"SURNAME": "last name", "FIRSTNAME": "first name", "LASTNAME": "last name", "FULLNAME": "name",
                "GIVENNAME": "first name", "DOB": "birth date", "SSN": "ssn", "PHONE": "phone", "EMAIL": "email",
                "ADDRESS": "address", "STREET": "address", "ZIP": "zip", "ZIPCODE": "zip", "POSTAL": "zip",
                "SEX": "sex", "GENDER": "sex"}
NAME_PARTS = {"FIRST": "first name", "GIVEN": "first name", "LAST": "last name", "FAMILY": "last name",
              "MAIDEN": "last name", "MIDDLE": "middle name", "FULL": "name"}
DATE_TYPES = ("DATE", "TIMESTAMP_NTZ", "TIMESTAMP_LTZ", "TIMESTAMP_TZ", "TIMESTAMP", "TIME")


def person_word(column: str, data_type: str = "") -> str | None:
    """what a column's name says it holds about a person, or None"""
    ts = R.tokens(column)
    if "BIRTH" in ts or "DOB" in ts:
        return "birth date"
    if (data_type or "").upper() in DATE_TYPES:
        return None
    for t in ts:
        if t in PERSON_WORDS:
            return PERSON_WORDS[t]
    if {"NAME", "NM"} & set(ts):
        for t in ts:
            if t in NAME_PARTS:
                return NAME_PARTS[t]
    return None


def accepted(rels: list[dict], dec: dict, audit: bool = False) -> list[dict]:
    """the relations in use; audit ones (who made or changed the row) only when a person confirmed them, or when asked"""
    said = dec.get("relations") or {}
    return [r for r in rels if said.get(r["id"]) == "confirmed"
            or (said.get(r["id"]) != "rejected" and r.get("best") and r["confidence"] >= ACCEPT
                and (audit or not R.audit(tuple(r["child"]), tuple(r["parent"]))))]


def _person(cols, profiles, proposals, words) -> tuple[int, list[str]]:
    ents = set(words["person_entities"])
    hits = []
    for c in cols:
        key = (c["database"], c["schema"], c["table"], c["column"])
        p = profiles.get(key) or {}
        if proposals.get(key) in ents:
            hits.append(f"{c['column']} ({proposals[key]})")
        elif any(R._share(p, f"n_{d}") >= 0.8 for d in ("phone", "email", "ssn")):
            hits.append(f"{c['column']} (values)")
        elif not proposals and person_word(c["column"], c.get("data_type")):
            hits.append(f"{c['column']} ({person_word(c['column'], c.get('data_type'))}?)")
    return len(hits), hits


def proposals(work_dir: str) -> dict:
    """{(db, schema, table, column): entity} from classify's review file, or {} before Classify ran"""
    try:
        import review    # core
        return {(r["database"], r["schema"], r["table"], r["column"]): r.get("proposed") for r in review.load(work_dir)}
    except Exception:
        return {}


def build(work_dir: str, u: dict) -> dict:
    tables, columns, profiles = store.catalog(work_dir)
    dec = store.decisions(work_dir)
    words = u["words"]
    props = proposals(work_dir)
    edges = accepted(store.all_relations(work_dir, dec), dec)
    tk = lambda x: store.tkey(*x[:3])
    cols_of = defaultdict(list)
    for c in columns:
        cols_of[store.tkey(c["database"], c["schema"], c["table"])].append(c)
    parents, children = defaultdict(set), defaultdict(set)
    key_use = defaultdict(lambda: defaultdict(int))    # table -> its column -> relations pointing at it
    out_cols = defaultdict(set)
    for r in edges:
        c, p = tk(r["child"]), tk(r["parent"])
        key_use[p][r["parent"][3]] += 1
        out_cols[c].add(r["child"][3])
        if c != p:
            parents[c].add(p)
            children[p].add(c)

    def reach(t):
        seen, todo = set(), deque([t])
        while todo:
            for x in children[todo.popleft()] - seen:
                seen.add(x)
                todo.append(x)
        return len(seen - {t})

    patient_w, visit_w = set(w.upper() for w in words["patient"]), set(w.upper() for w in words["visit"])
    info = []
    for t in tables:
        k = store.tkey(t["database"], t["schema"], t["table"])
        cols = cols_of.get(k, [])
        dates = [c["column"] for c in cols if c["data_type"] in ("DATE", "TIMESTAMP_NTZ")]
        n_in, n_out = len(children[k]), len(parents[k])
        role = ("lookup" if n_in and not n_out and len(cols) <= 6 and (t.get("rows") or 0) <= 10_000
                else "hub" if n_in >= 2 else "bridge" if n_out >= 2 and len(cols) <= len(out_cols[k]) + 3
                else "event" if n_out and dates else "detail" if n_out else "hub" if n_in else "alone")
        n_person, person = _person(cols, profiles, props, words)
        name_t = set(R._singular(x) for x in R.tokens(t["table"]))
        keys = sorted(key_use[k].items(), key=lambda kv: -kv[1])
        info.append({"key": k, "database": t["database"], "schema": t["schema"], "table": t["table"], "rows": t.get("rows"),
                     "columns": len(cols), "role": role, "in": n_in, "out": n_out, "reach": reach(k), "dates": dates,
                     "person": person, "key_column": keys[0][0] if keys else None,
                     "patient_word": bool(name_t & patient_w or any(set(R.stem(c, words["key_suffix"])) & patient_w for c, _ in keys[:1])),
                     "visit_word": bool(name_t & visit_w or any(set(R.stem(c, words["key_suffix"])) & visit_w for c, _ in keys[:1])),
                     "parents": sorted(parents[k]), "children": sorted(children[k]),
                     "said": (dec.get("tables") or {}).get(k) or {}})
    by = {x["key"]: x for x in info}
    for x in info:
        if x["said"].get("role"):
            x["role"] = x["said"]["role"]

    def twins(key):
        """tables with the same rows as this one that point to it and that it points to: one thing split in two
        tables (a visit and its billing part), so a column that points to a twin points to the root"""
        t = by.get(key)
        if not t:
            return []
        return sorted(k for k in set(t["parents"]) & set(t["children"])    # a copy in another schema (the same name) is not a twin
                      if k != key and by[k]["table"] != t["table"] and by[k]["rows"] is not None and by[k]["rows"] == t["rows"])

    def merge(suggested, measure):
        """one suggestion per thing: twins fold into the one with the most of measure (person columns, dates)"""
        out, seen = [], set()
        for sg in suggested:
            if sg["table"] in seen:
                continue
            group = [sg["table"]] + twins(sg["table"])
            seen.update(group)
            best = max(group, key=lambda k: (measure(by[k]), k == sg["table"]))
            column = sg["column"] if best == sg["table"] else (by[best]["key_column"] or sg["column"])
            why = sg["why"] + (f"; the same rows as {', '.join(g.split('.')[-1] for g in group if g != best)}: one thing in two tables"
                               if len(group) > 1 else "")
            out.append(dict(sg, table=best, column=column, why=why, twins=[g for g in group if g != best]))
        return out

    # roots: suggestions, then what a person chose
    pat = sorted(((x["reach"] + 3 * min(len(x["person"]), 3) + 2 * x["patient_word"], x) for x in info
                  if x["role"] != "lookup" and (x["in"] or x["person"])), key=lambda sx: -sx[0])
    suggest_p = [{"table": x["key"], "column": x["key_column"], "score": s,
                  "why": f"reached by {x['reach']} tables" + (f"; person columns: {', '.join(x['person'][:4])}" if x["person"] else "")
                  + ("; the name says patient" if x["patient_word"] else "")} for s, x in pat[:4] if s > 0]
    suggest_p = merge(suggest_p, lambda x: len(x["person"]))[:3]
    chosen = (dec.get("roots") or {}).get("patient") or None
    patient = chosen or (suggest_p[0] if suggest_p else None)
    vis = []
    if patient and patient["table"] in by:
        for x in info:
            mine = {patient["table"], *twins(patient["table"])}
            if mine & set(x["parents"]) and x["role"] != "lookup" and x["key"] not in mine and x["table"] != by[patient["table"]]["table"]:
                vis.append((x["in"] + 2 * x["visit_word"] + (1 if x["dates"] else 0), x))
    vis.sort(key=lambda sx: -sx[0])
    suggest_v = [{"table": x["key"], "column": x["key_column"], "score": s,
                  "why": f"points to the patient root, {x['in']} tables point to it" + ("; has dates" if x["dates"] else "")
                  + ("; the name says visit" if x["visit_word"] else "")} for s, x in vis[:4] if s > 0]
    suggest_v = merge(suggest_v, lambda x: len(x["dates"]))[:3]
    visit = (dec.get("roots") or {}).get("visit") or (suggest_v[0] if suggest_v else None)

    # the tree from the patient root
    tree, level = [], {}
    if patient and patient["table"] in by:
        level[patient["table"]] = 0
        todo = deque([patient["table"]])
        while todo:
            t = todo.popleft()
            for c in sorted(children[t]):
                if c not in level:
                    level[c] = level[t] + 1
                    via = next((r for r in edges if tk(r["child"]) == c and tk(r["parent"]) == t), None)
                    tree.append({"table": c, "level": level[c], "parent": t, "via": via["child"][3] if via else None,
                                 "to": via["parent"][3] if via else None})
                    todo.append(c)
    for x in info:
        x["level"] = level.get(x["key"])
    return {"tables": info, "edges": len(edges),
            "roots": {"patient": {"chosen": chosen, "current": patient, "suggested": suggest_p, "twins": twins(patient["table"]) if patient else []},
                      "visit": {"chosen": (dec.get("roots") or {}).get("visit"), "current": visit, "suggested": suggest_v,
                                "twins": twins(visit["table"]) if visit else []}},
            "tree": tree, "unreached": sorted(x["key"] for x in info if x["level"] is None)}
