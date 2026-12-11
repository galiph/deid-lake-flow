"""Verify job: row counts, a PHI scan of the not-PHI columns, the joins."""
from deidlake.common import load_job, say

job, P, cfg = load_job()
import handoff  # noqa: E402

t = (P.get("table") or "").strip()
lines = handoff.verify_lines(tables={tuple(t.split(".", 2))} if t else None)
flag = [l for l in lines if l.get("flag")]
for l in flag:
    print(f"{l['flag']} {l.get('table', '')}.{l.get('column') or l.get('joins_with') or ''}: {l.get('why') or ''}")
b = sum(l["flag"] == "BLOCK" for l in flag)
say("verify")(f"{len(lines)} lines: {b} BLOCK, {len(flag) - b} WARN")
raise SystemExit(1 if b else 0)
