"""profile: the bar from its "[i/n] DB.SCHEMA.TABLE: ..." lines, the result from SUMMARY."""
import re

STEP = re.compile(r"^(?:\[([a-z]+)\] )?\[(\d+)/(\d+)\] (\S+)")


def parse(lines, params, out):
    m = next((STEP.match(l) for l in reversed(lines) if STEP.match(l)), None)
    if m:
        i, n = int(m.group(2)), int(m.group(3))
        part = m.group(1) or "head"
        out["progress"] = {"done": i, "total": n, "pct": i / max(n, 1), "text": f"{part} {i}/{n} {m.group(4).rstrip(':')}"}
    s = next((l for l in reversed(lines) if l.startswith("SUMMARY:")), None)
    if s:
        out["result"] = s[len("SUMMARY:"):].split("->")[0].strip()
