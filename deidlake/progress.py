"""Read a job's log for the UI: a progress bar, a one-line result and the error line of a failed job. Pure functions."""
from __future__ import annotations

import re

ERROR = re.compile(r"(Error|Exception|Traceback|Killed|OutOfMemory|FAILED|failed:)")
STEP_OF = re.compile(r"^\[(\w+)\] (\d+)/(\d+)\b ?(.*)$")


def _last(rx, lines):
    for line in reversed(lines):
        m = rx.search(line)
        if m:
            return m
    return None


def parse(step: str, text: str, params: dict | None = None) -> dict:
    """-> {progress: {done, total, pct, text} | None, result: str | None, error: str | None}"""
    L = text.replace("\r", "\n").splitlines()
    out = {"progress": None, "result": None, "error": None}
    import stages as REG
    mod = REG.progress_module(step)
    if mod is not None:
        mod.parse(L, params, out)
    else:
        m = _last(re.compile(r"^\[" + re.escape(step) + r"\] (.*)$"), L)
        if m:
            out["result"] = m.group(1)[:300]
        p = _last(STEP_OF, L)                                     # "[step] 3/10 ..." lines: a bar
        if p and p.group(1) == step:
            a, b = int(p.group(2)), int(p.group(3))
            out["progress"] = {"done": a, "total": b, "pct": a / max(1, b), "text": p.group(4)[:120]}
    err = next((line.strip() for line in reversed(L) if ERROR.search(line) and "WARN" not in line), None)
    out["error"] = err[:300] if err else None
    return out
