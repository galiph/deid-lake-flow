"""The review page's data: the column names to decide, the values of one (head, tail, shapes), and the decisions.
Ported from the original tool's review app; the logic is in the core module review.py."""
from __future__ import annotations

import contextlib
import io
import os
from collections import defaultdict

_cache: dict = {"stamp": None, "work": None, "profiles": {}, "rows": {}}


def _review():
    import review
    return review


def fresh(work_dir: str):
    """(profiles, rows by column name), read again when the review file changed (Classify ran)"""
    review = _review()
    path = os.path.join(work_dir, "mapping", "mapping_review.csv")
    stamp = os.path.getmtime(path) if os.path.exists(path) else None
    if stamp != _cache["stamp"] or work_dir != _cache["work"]:
        rows = defaultdict(list)
        for r in (review.load(work_dir) if stamp else []):
            rows[r["column"]].append(r)
        _cache.update(stamp=stamp, work=work_dir, profiles=review._profiles(work_dir) if stamp else {}, rows=rows)
    return _cache["profiles"], _cache["rows"]


def items(work_dir: str) -> dict:
    review = _review()
    profiles, rows = fresh(work_dir)
    if not rows:
        return {"tables": [], "items": [], "waiting": [], "policy": None, "entities": list(review.ENTITIES), "empty": True}
    review.export(work_dir) if not os.path.exists(review._decisions_path(work_dir)) else None
    return dict(review.catalog(work_dir, profiles), entities=list(review.ENTITIES))


def detail(work_dir: str, column: str, scope: str = "") -> dict:
    review = _review()
    profiles, rows = fresh(work_dir)
    if column not in rows:
        raise ValueError(f"unknown column: {column}")
    d = review.detail(rows[column], profiles, work_dir, scope=scope)
    # the values shown that PHI Guard suspects (kept by Classify), to mark them
    import classify
    suspects = {v for r in rows[column] if not scope or review._table_key(r) == scope or review._table_key(r).startswith(scope + ".")
                for v in classify._read_tail(work_dir, r, "guard").get(column) or []}
    d["suspects"] = sorted({str(x[0]) for k in ("head", "tail", "longest") for x in d[k] if str(x[0]).strip() in suspects})
    d["related"] = review.related(column, work_dir)            # None: the relations are not built yet
    return d


def decide(work_dir: str, body: dict) -> str:
    """one action of the review page -> the message it shows"""
    review = _review()
    _, rows = fresh(work_dir)
    what, col = body.get("action"), body.get("column", "")
    if what in ("decide", "decide_table", "decide_tables", "decide_proposals", "old_approvals") and col not in rows:
        raise ValueError(f"unknown column: {col}")
    dec = (body.get("decision") or "").strip().lower()
    if dec == "drop":
        raise ValueError("columns are never dropped: decide masked")
    if what == "decide":
        review.save_decision(col, dec, work_dir)
        return "saved"
    if what == "decide_table":
        if not any(review._table_key(r) == body["table"] for r in rows[col]):
            raise ValueError(f"unknown column: {body['table']}.{col}")
        review.save_table_decision(body["table"], col, dec, work_dir)
        return "saved for this table" if dec else "back to the decision for every table"
    if what == "decide_tables":
        n = review.decide_tables(col, body["tables"], dec, work_dir)
        return f"saved for {n} table(s) only" if dec else f"{n} table(s) back to the decision for every table"
    if what == "decide_proposals":
        n = review.decide_proposals(col, body.get("tables"), work_dir)
        return f"every table has its own proposal now; {n} of them changed" if n else "every table has its own proposal now"
    if what == "old_approvals":
        n = review.settle_old_approvals(col, bool(body.get("keep")), work_dir)
        return f"{n} table(s): " + ("the approval is now that table's own decision" if body.get("keep") else "approval removed, your decision counts")
    if what == "approve":
        undo = bool(body.get("undo"))
        done, skipped, clashing = review.approve(body.get("columns"), body.get("table"), work_dir, undo=undo)
        return (f"{done} columns {'no longer approved' if undo else 'approved'}"
                + (f", {skipped} skipped (not decided yet)" if skipped else "")
                + (f", {clashing} column name(s) skipped: the tables would get different entities, decide it first" if clashing else ""))
    if what == "build_map":
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            review.build_map(work_dir, schema=body.get("schema") or None)
        return out.getvalue().strip()
    raise ValueError(f"unknown action: {what}")
