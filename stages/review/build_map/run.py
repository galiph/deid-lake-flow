"""Build map job: deid_map.json per schema from the decisions and approvals."""
from deidlake.common import load_job, say

job, P, cfg = load_job()
import review  # noqa: E402

maps = review.build_map(schema=(P.get("schema") or "").strip() or None)
say("build_map")(f"{sum(len(m) for m in maps.values())} tables in {len(maps)} map(s)")
