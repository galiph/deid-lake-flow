"""Discover job: the catalog of the tables in scope (metadata only)."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
import discover  # noqa: E402  (core: after load_job)

dbs = [d.strip() for d in (P.get("databases") or "").split(",") if d.strip()] or None
sc = scope_of(cfg, P)
if not dbs and isinstance(sc, dict) and sc and all("." in k for k in sc):
    dbs = sorted({k.rpartition(".")[0] for k in sc})       # the scope names its databases: read only those
tables, columns = discover.discover(databases=dbs, schemas=sc)
say("discover")(f"{len(tables)} tables, {len(columns)} columns")
