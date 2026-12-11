"""Profile job: one profile file per table, computed in Snowflake (aggregates only)."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
import profiler  # noqa: E402

profiler.profile(schemas=scope_of(cfg, P), sample_rows=int(P.get("sample_rows") or profiler.SAMPLE_ROWS),
                 restart=bool(P.get("restart")))
say("profile")("done")
