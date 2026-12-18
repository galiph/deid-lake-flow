"""scan: the bar from its "i/n profile ..." lines."""
import re

STEP = re.compile(r"^(\d+)/(\d+) profile (.*)")


def parse(lines, params, out):
    m = next((STEP.match(l) for l in reversed(lines) if STEP.match(l)), None)
    if m:
        i, n = int(m.group(1)), int(m.group(2))
        out["progress"] = {"done": i - 1, "total": n, "pct": (i - 1) / max(n, 1), "text": f"{i}/{n} {m.group(3)}"}
