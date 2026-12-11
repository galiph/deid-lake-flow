"""run_table: the bar from its "n/4 ..." lines, the result from its last line."""
import re

STEP = re.compile(r"^(\d)/4 (\w+)")


def parse(lines, params, out):
    m = next((STEP.match(l) for l in reversed(lines) if STEP.match(l)), None)
    r = next((l.split("] ", 1)[1] for l in reversed(lines) if l.startswith("[run_table] ")), None)
    if m:
        n = int(m.group(1))
        done = 4 if r and r.endswith(": ok") else n - 1
        out["progress"] = {"done": done, "total": 4, "pct": done / 4, "text": f"{n}/4 {m.group(2)}"}
    out["result"] = r
