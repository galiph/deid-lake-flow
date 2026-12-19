"""Discover job: the catalog of the tables in scope (names and types only, no table data), through the source layer:
the same step on every database (Snowflake: the original tool's INFORMATION_SCHEMA reads)."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
from deidlake.understand import source  # noqa: E402  (after load_job)

dbs = [d.strip() for d in (P.get("databases") or "").split(",") if d.strip()] or None
src = source.open_source(cfg)
try:
    src.discover(cfg["work_dir"], scope_of(cfg, P), databases=dbs, say=say("discover"))
finally:
    src.close()
