"""Check job: the map against the profiles (BLOCK / WARN lines)."""
from deidlake.common import load_job, say

job, P, cfg = load_job()
import handoff  # noqa: E402

t = (P.get("table") or "").strip()
lines = handoff.check_lines(tables={tuple(t.split(".", 2))} if t else None)
for l in lines:
    if l["flag"]:
        print(f"{l['flag']} {l['database']}.{l['schema']}.{l['table']}.{l['column']}: {l['why']}")
b, w = sum(l["flag"] == "BLOCK" for l in lines), sum(l["flag"] == "WARN" for l in lines)
say("check")(f"{len(lines)} columns: {b} BLOCK, {w} WARN")
raise SystemExit(1 if b else 0)
