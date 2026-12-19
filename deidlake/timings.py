"""How long things took: per job (runs/), per step, and per item inside a job (a table, a database, a part of a run),
read from the job's times.tsv (deidlake/stamp.py). Pure reading; nothing here touches the source.

An item is a line "[i/n] what ...", "[step] i/n what ..." or "i/n what ...". A stage says in its stage.yaml whether
such a line is written when the item ended (`timing: after`, the default: profile, discover) or when it starts
(`timing: before`: run_table's "1/5 map", "2/5 check", ...)."""
from __future__ import annotations

import re
from pathlib import Path

from . import jobs as J

ITEM = re.compile(r"^\s*(?:\[(?P<tag>[A-Za-z_][\w ]*)\]\s*)?\[?(?P<i>\d+)/(?P<n>\d+)\]?:?\s+(?P<what>.*)$")
ELAPSED = re.compile(r"\s+\d+(?:\.\d+)?s$")
ROWS = re.compile(r"([\d,]+) rows")
COLS = re.compile(r"(\d+) cols")


def _facts(what: str) -> dict:
    """what an item line says about its table: columns, rows, sampled, failed (the Profile and Discover lines)"""
    rest = ELAPSED.sub("", what.strip()).partition(": ")[2]
    r, c = ROWS.search(rest), COLS.search(rest)
    return {"rows": int(r.group(1).replace(",", "")) if r else None, "cols": int(c.group(1)) if c else None,
            "sampled": "(sample)" in rest, "failed": rest.startswith("failed")}


def schema_of(label: str) -> str | None:
    """DB.SCHEMA of an item named DB.SCHEMA.TABLE, else None"""
    parts = label.split(".")
    return ".".join(parts[:2]) if len(parts) >= 3 else None


def _label(what: str) -> str:
    what = ELAPSED.sub("", what.strip())
    return re.split(r":\s|\s{2,}", what, maxsplit=1)[0][:120] or "(item)"


def marks(job: Path) -> list[tuple[float, str]]:
    p = job / "times.tsv"
    out = []
    if p.exists():
        for line in p.read_text(errors="replace").splitlines():
            t, _, text = line.partition("\t")
            try:
                out.append((float(t), text))
            except ValueError:
                pass
    return out


def items(job: Path, timing: str = "after", end: float | None = None) -> list[dict]:
    """-> [{i, n, label, seconds}] in the order they came; seconds of the last item of a `before` job runs to the end"""
    ms = marks(job)
    end = J.duration(job) if end is None else end
    seen = []                                                # (index in ms, match)
    for k, (t, text) in enumerate(ms):
        m = ITEM.match(text)
        if m:
            seen.append((k, m))
    out = []
    last_of: dict[tuple, float] = {}                         # (tag, n) -> when the previous item of that run came
    for x, (k, m) in enumerate(seen):
        t = ms[k][0]
        if timing == "before":
            sec = (ms[seen[x + 1][0]][0] if x + 1 < len(seen) else end) - t
        else:                                                # since the previous item of the same run, else the line before
            key = (m.group("tag"), m.group("n"))
            sec = t - last_of.get(key, ms[k - 1][0] if k > 0 else 0.0)
            last_of[key] = t
        label = _label(m.group("what"))
        out.append({"i": int(m.group("i")), "n": int(m.group("n")), "label": label, "schema": schema_of(label), "tag": m.group("tag"),
                    "seconds": round(max(sec, 0.0), 2), **_facts(m.group("what"))})
    return out


def job_times(cfg: dict, job: Path, with_items: bool = False) -> dict:
    import stages as REG
    i = J.info(job)
    s = REG.spec(i["step"]) or {}
    its = items(job, s.get("timing", "after"))
    secs = [x["seconds"] for x in its]
    out = {"name": job.name, "step": i["step"], "label": i.get("label") or "", "status": J.status(job),
           "started": i.get("started"), "duration": round(J.duration(job), 2), "timed": (job / "times.tsv").exists(),
           "items": len(its), "item_total": round(sum(secs), 2),
           "item_avg": round(sum(secs) / len(secs), 2) if secs else None, "item_max": max(secs) if secs else None}
    if with_items:
        out["item_list"] = its
    return out


def overview(cfg: dict, limit: int = 1000) -> dict:
    """-> {steps: [{step, runs, done, total, avg, max, last, items, item_avg}], jobs: [job_times ...]}"""
    jobs = [job_times(cfg, j) for j in J.all_jobs(cfg)[:limit]]
    by: dict[str, list[dict]] = {}
    for j in jobs:
        by.setdefault(j["step"], []).append(j)
    steps = []
    for step, js in by.items():
        done = [j for j in js if j["status"] == "done"]
        d = [j["duration"] for j in done]
        n_items = sum(j["items"] for j in done)
        steps.append({"step": step, "runs": len(js), "done": len(done), "total": round(sum(d), 2),
                      "avg": round(sum(d) / len(d), 2) if d else None, "max": max(d) if d else None,
                      "last": js[0]["duration"] if js else None, "items": n_items,
                      "item_avg": round(sum(j["item_total"] for j in done) / n_items, 2) if n_items else None})
    steps.sort(key=lambda s: -s["total"])
    return {"steps": steps, "jobs": jobs}


def by_schema(cfg: dict, step: str = "profile", limit: int = 1000) -> dict:
    """the tables a step has done, per DB.SCHEMA, each table once (its newest run): {schemas: [{schema, tables,
    seconds, avg, max, rows, failed, sampled, slowest}], tables: [{schema, table, seconds, rows, cols, ...}]}"""
    import stages as REG
    timing = (REG.spec(step) or {}).get("timing", "after")
    seen: dict[str, dict] = {}
    for job in J.all_jobs(cfg, step)[:limit]:                    # newest first: for each part (head, tail, longest) of
        for it in items(job, timing):                            # a table, the first time it is seen wins
            if not it["schema"]:
                continue
            part = it["tag"] or "head"
            t = seen.setdefault(it["label"], {"label": it["label"], "schema": it["schema"], "table": it["label"].split(".", 2)[2],
                                              "job": job.name, "parts": {}, "rows": None, "cols": None, "failed": False, "sampled": False})
            if part in t["parts"]:
                continue
            t["parts"][part] = it["seconds"]
            if part == "head":
                t.update({k: it[k] for k in ("rows", "cols", "failed", "sampled") if k in it}, job=job.name)
            else:
                t["failed"] = t["failed"] or it.get("failed", False)
    for t in seen.values():
        t["seconds"] = round(sum(t["parts"].values()), 2)
    groups: dict[str, list[dict]] = {}
    for t in seen.values():
        groups.setdefault(t["schema"], []).append(t)
    schemas = []
    for sch, ts in groups.items():
        secs = [t["seconds"] for t in ts]
        rows = [t["rows"] for t in ts if t["rows"] is not None]
        slow = max(ts, key=lambda t: t["seconds"])
        schemas.append({"schema": sch, "tables": len(ts), "seconds": round(sum(secs), 2), "avg": round(sum(secs) / len(secs), 2),
                        "max": slow["seconds"], "slowest": slow["table"], "rows": sum(rows) if rows else None,
                        "failed": sum(t["failed"] for t in ts), "sampled": sum(t["sampled"] for t in ts),
                        "rows_per_second": round(sum(rows) / sum(secs)) if rows and sum(secs) else None})
    schemas.sort(key=lambda x: -x["seconds"])
    tables = sorted(seen.values(), key=lambda t: -t["seconds"])
    return {"step": step, "schemas": schemas, "tables": tables}
