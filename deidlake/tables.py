"""The tables page: every table of the review with where it stands now, read again on each request (no build step):
columns approved and left, free text, the map, the deid and the checks. And the run of one table:

    1. map      the deid map of its schema again (review.build_map), from the approvals
    2. check    the map against the profile of the real data (handoff.check_lines): a BLOCK line stops here
    3. deid     the table into the lake (Spark NLP for Healthcare, the licence of config.yaml)
    4. compare  COMPARE_ROWS rows read again and deidentified the same way: per column the share that changed
    5. verify   row counts, a scan of the not-PHI columns for values that still look like PHI, the joins

Ported from the original tool's tables page. The result of each step goes to <work_dir>/board/results/<table>.json
(names, counts and flags; no values). Import after deidlake.config.apply().
"""
from __future__ import annotations

import glob
import json
import os
import time

COMPARE_ROWS = 1000


def _result_path(work_dir, key):
    return os.path.join(work_dir, "board", "results", ".".join(key) + ".json")


def read_result(work_dir, key):
    try:
        with open(_result_path(work_dir, key)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_result(work_dir, key, data):
    path = _result_path(work_dir, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(data, f, indent=1)
    os.replace(path + ".tmp", path)


def data(work_dir: str, running: dict[str, str] | None = None) -> dict:
    """running: {"DB.SCHEMA.TABLE": job name} of the run_table jobs running now"""
    import pyarrow.parquet as pq

    import lake
    import review

    running = running or {}
    path = os.path.join(work_dir, "mapping", "mapping_review.csv")
    rows = review.load(work_dir) if os.path.exists(path) else []
    approved, sources = review.read_approved(work_dir), review._sources(work_dir)
    index, by_table = {}, {}
    for r in rows:                                              # the same order as the review page
        key = (r["database"], r["schema"], r["table"])
        index.setdefault(key, len(index))
        by_table.setdefault(key, []).append(r)
    cat = os.path.join(work_dir, "catalog", "tables.parquet")
    size = {(t["database"], t["schema"], t["table"]): t for t in pq.read_table(cat).to_pylist()} if os.path.exists(cat) else {}
    maps = {}
    for p in glob.glob(os.path.join(work_dir, "mapping", "*", "*", "deid_map.json")):
        db, schema = p.split(os.sep)[-3:-1]
        try:
            with open(p) as f:
                maps.update({(db, schema, t): m for t, m in json.load(f).items()})
        except (OSError, ValueError):
            pass
    done = {(s.get("database") or "", s["schema"], s["table"]): s for s in lake.status(work_dir)}

    out = []
    for key, rs in by_table.items():
        now = {r["column"]: review._now(r, sources, approved)[0] for r in rs}
        n_approved = sum(1 for r in rs if approved.get(review._table_key(r), {}).get(r["column"]) is not None)
        undecided = sum(1 for e in now.values() if e is None)
        free = sorted(c for c, e in now.items() if e in review.TEXT_ENTITIES)
        table_map = maps.get(key)
        want = {c: (None if e is None else "" if e == "none" else e) for c, e in now.items()}    # None: undecided
        differ = [] if table_map is None else (
            [f"{c}: map {table_map[c] or 'not PHI'}, now {'undecided' if want[c] is None else want[c] or 'not PHI'}"
             for c in want if c in table_map and table_map[c] != want[c]]
            + [f"{c}: not in the map" for c in want if c not in table_map]
            + [f"{c}: in the map, not in the table" for c in table_map if c not in want])
        map_state = "none" if table_map is None else "out of date" if differ else "up to date"
        st, res = done.get(key), read_result(work_dir, key)
        deid_state = "" if not st else "earlier run" if st.get("source") == "earlier run" else "done"
        left = len(rs) - n_approved
        if res and res.get("map") is not None and deid_state == "done" and table_map is not None and res["map"] != table_map:
            deid_state = "done, map changed since"
        name = ".".join(key)
        state = ("running" if name in running
                 else "deid done" if deid_state == "done" and not (res or {}).get("verify", {}).get("block")
                 else "deid done, verify BLOCK" if deid_state == "done"
                 else "check BLOCK" if (res or {}).get("result") == "blocked"
                 else "deid failed" if (res or {}).get("result", "").startswith("failed")
                 else "waiting: free text" if not left and free
                 else "ready for deid" if not left
                 else "to approve")
        t = size.get(key) or {}
        out.append({"id": index[key], "name": name, "database": key[0], "schema": key[1], "table": key[2], "rows": t.get("rows"),
                    "columns": len(rs), "approved": n_approved, "left": left, "undecided": undecided, "free_text": free,
                    "map": map_state, "map_differs": differ[:30], "deid": deid_state,
                    "deid_rows": (st or {}).get("rows") if deid_state.startswith("done") else None,
                    "finished": (st or {}).get("finished", "") if deid_state.startswith("done") else "",
                    "state": state, "job": running.get(name), "result": res})
    for name, why in review._waiting(work_dir, set(index)):    # in the list, not in the review yet
        db, schema, table = name.split(".", 2)
        t = size.get((db, schema, table)) or {}
        out.append({"id": None, "name": name, "database": db, "schema": schema, "table": table, "rows": t.get("rows"),
                    "columns": None, "approved": 0, "left": None, "undecided": None, "free_text": [], "map": "none",
                    "map_differs": [], "deid": "", "deid_rows": None, "finished": "", "state": why, "job": running.get(name),
                    "result": read_result(work_dir, (db, schema, table))})
    return {"tables": out, "made": time.strftime("%H:%M:%S")}


def run_table(name: str, work_dir: str, license_file: str, start_spark, say=print) -> str:
    """map -> check -> deid -> compare -> verify for one table; returns the result ("ok", "blocked", "verify BLOCK", "failed: ...")"""
    import board
    import deid
    import handoff
    import lake
    import review

    db, schema, table = name.split(".", 2)
    key = (db, schema, table)
    res = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "result": "running"}
    write_result(work_dir, key, res)

    def end(result, **more):
        res.update(more, result=result, finished=time.strftime("%Y-%m-%d %H:%M:%S"))
        res["problems"] = board.problems(res)
        write_result(work_dir, key, res)
        say(f"result: {result}")
        return result

    say("1/5 map: the deid map of the schema, from the approvals")
    review.build_map(work_dir=work_dir, schema=f"{db}.{schema}")
    todo = [t for t in deid.load_maps(work_dir, {f"{db}.{schema}": [table]}) if t[:3] == key]
    if not todo:
        return end("failed: no map for the table (a column is not decided)")
    table_map = todo[0][3]
    res["map"] = handoff._maps(work_dir).get(key)
    if any(e in review.TEXT_ENTITIES for e in table_map.values()):
        return end("failed: the table has a free_text column: it waits for the free text step",
                   free_text=sorted(c for c, e in table_map.items() if e in review.TEXT_ENTITIES))

    say("2/5 check: the map against the profile of the real data")
    lines = handoff.check_lines(work_dir, tables={key})
    flagged = [{"column": l["column"], "flag": l["flag"], "why": l["why"]} for l in lines if l["flag"]]
    res["check"] = {"columns": len(lines), "block": sum(l["flag"] == "BLOCK" for l in flagged),
                    "warn": sum(l["flag"] == "WARN" for l in flagged), "lines": flagged}
    write_result(work_dir, key, res)
    say(f"    {res['check']['block']} BLOCK, {res['check']['warn']} WARN")
    for l in flagged:
        say(f"    {l['flag']} {l['column']}: {l['why']}")
    if res["check"]["block"]:
        return end("blocked")

    say("3/5 deid")
    if not license_file or not os.path.exists(license_file):
        return end("failed: no licence file: upload it on the Config page")
    if not os.path.exists(deid.SHIFT_FILE):
        return end("failed: no date shift saved on this machine (Config page)")
    spark = start_spark()
    notes = []
    counts = deid.deid(spark, schemas={f"{db}.{schema}": [table]}, restart=True, work_dir=work_dir,
                       say=lambda line: (notes.append(line), say(line)))
    st = next((s for s in lake.status(work_dir) if (s.get("database") or "", s["schema"], s["table"]) == key), None)
    if not counts.get("ok") or not st:
        why = next((n.split(": ", 1)[1] for n in notes if n.startswith("[") and table in n and ": " in n), "see the log")
        return end(f"failed: deid: {why[:300]}")
    res["deid"] = {k: st.get(k) for k in ("rows", "columns", "deidentified", "dropped", "finished")}
    res["deid"]["dates_set_to_null"] = sum((st.get("dates_set_to_null") or {}).values())
    write_result(work_dir, key, res)

    say(f"4/5 compare: {COMPARE_ROWS} rows before and after deid")
    try:
        cmp = deid.compare(spark, f"{db}.{schema}", table, n=COMPARE_ROWS, work_dir=work_dir)
        res["compare"] = cmp
        if cmp:
            say(f"    PHI columns: {cmp['phi_changed_pct']}% of {cmp['phi_cells']:,} filled cells changed; "
                f"{len(cmp['not_changed'])} PHI columns not changed, {len(cmp['changed_without_entity'])} changed without an entity")
            for c in cmp["columns"]:
                say(f"    {c['column']:<40} {c['entity']:<12} " + ("all null" if c["changed_pct"] is None else f"{c['changed_pct']:5.1f}% changed")
                    + c["note"] + (f"   <-- {c['flag']}" if c["flag"] else ""))
    except Exception as e:    # the deid is written; the comparison is extra
        res["compare"] = {"error": str(e)[:300]}
        say(f"    compare failed: {str(e)[:300]}")
    write_result(work_dir, key, res)

    say("5/5 verify: row counts, a scan for values that still look like PHI, the joins")
    lines = handoff.verify_lines(work_dir, tables={key}, say=say)
    count = next((l for l in lines if l.get("table") == table and not l.get("column") and not l.get("joins_with")), {})
    flagged = [{"column": l.get("column") or "", "joins_with": l.get("joins_with") or "", "flag": l["flag"], "why": l.get("why") or ""}
               for l in lines if l.get("flag")]
    res["verify"] = {"rows_source": count.get("rows_source"), "rows_lake": count.get("rows_lake"),
                     "block": sum(l["flag"] == "BLOCK" for l in flagged), "warn": sum(l["flag"] == "WARN" for l in flagged),
                     "joins": sum(1 for l in lines if l.get("joins_with")), "lines": flagged}
    say(f"    rows {count.get('rows_source')} -> {count.get('rows_lake')}; {res['verify']['block']} BLOCK, {res['verify']['warn']} WARN")
    for l in flagged:
        say(f"    {l['flag']} {l['column'] or l['joins_with']}: {l['why']}")
    return end("verify BLOCK" if res["verify"]["block"] else "ok")
