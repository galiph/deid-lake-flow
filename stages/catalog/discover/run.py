"""Discover job: the catalog of the tables in scope (metadata only)."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
import discover  # noqa: E402  (core: after load_job)

dbs = [d.strip() for d in (P.get("databases") or "").split(",") if d.strip()] or None
tables, columns = discover.discover(databases=dbs, schemas=scope_of(cfg, P))
say("discover")(f"{len(tables)} tables, {len(columns)} columns")
