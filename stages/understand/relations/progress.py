"""relations: the bar from its "i/n overlap" lines."""
import re

STEP = re.compile(r"^(\d+)/(\d+) overlap")


def parse(lines, params, out):
    m = next((STEP.match(l) for l in reversed(lines) if STEP.match(l)), None)
    if m:
        i, n = int(m.group(1)), int(m.group(2))
        out["progress"] = {"done": i, "total": n, "pct": i / max(n, 1), "text": f"{i}/{n} value tests"}
