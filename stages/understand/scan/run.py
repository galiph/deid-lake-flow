"""Scan job: catalog + profiles of a DuckDB / SQLAlchemy source (Snowflake: the Discover and Profile steps)."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
import discover  # noqa: E402  (core: after load_job)
from deidlake.understand import scan, source, store  # noqa: E402

if source.kind_of(cfg) == "snowflake":
    raise SystemExit("the source is Snowflake: run Discover and Profile (Catalog) instead")
src = source.open_source(cfg)
try:
    n = int(P.get("sample_rows") or store.settings(cfg)["sample_rows"])
    t, c = scan.scan(src, cfg["work_dir"], discover.selector(scope_of(cfg, P)), sample_rows=n, say=say("scan"))
finally:
    src.close()
say("scan")(f"{t} tables, {c} columns profiled")
