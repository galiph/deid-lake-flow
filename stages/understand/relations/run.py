"""Relations job: declared keys, name hints and value overlap tests -> work/understand/relations.json."""
import time

from deidlake.common import load_job, say

job, P, cfg = load_job()
from deidlake.understand import relations, source, store  # noqa: E402

u = store.settings(cfg)
if P.get("max_pairs"):
    u["max_pairs"] = int(P["max_pairs"])
tables, _, _ = store.catalog(cfg["work_dir"])
if not tables:
    raise SystemExit("no catalog yet: run Scan (or Discover and Profile for Snowflake) first")
src = source.open_source(cfg)
try:
    if source.kind_of(cfg) == "snowflake":
        declared = src.declared_keys(sorted({t["database"] for t in tables}))
    else:
        declared = src.declared_keys()
    want = {store.tkey(t["database"], t["schema"], t["table"]) for t in tables}
    declared = [(c, p) for c, p in declared if store.tkey(*c[:3]) in want and store.tkey(*p[:3]) in want]
    say("relations")(f"{len(declared)} declared foreign key columns")
    from deidlake.understand import viewjoins
    _, columns, _ = store.catalog(cfg["work_dir"])
    dbs = sorted({t["database"] for t in tables})
    try:                                 # the views of the scope's databases, in any schema: their joins are hints
        vs = [v for v in src.views(dbs) if v[0] in dbs]
        vj = viewjoins.read(vs, columns, getattr(src.dialect, "name", source.kind_of(cfg)) if src.dialect else source.kind_of(cfg))
    except Exception as e:               # noqa: BLE001 without the views the step still works
        vj = {"pairs": [], "views": 0, "readable": 0, "parsed": 0}
        say("relations")(f"views not read: {str(e)[:200]}")
    say("relations")(f"{vj['views']} views in the databases, {vj['readable']} with a definition the role can read, "
                     f"{vj['parsed']} with joins between catalog tables: {len(vj['pairs'])} column pairs")
    out = relations.find(src, cfg["work_dir"], u, declared=declared, view_pairs=vj["pairs"],
                         again=bool(P.get("again")), say=say("relations"))
    out["views"] = {k: vj[k] for k in ("views", "readable", "parsed")} | {"pairs": len(vj["pairs"])}
finally:
    src.close()
out.update(made=time.strftime("%Y-%m-%d %H:%M:%S"), source=source.kind_of(cfg))
store.save_relations(cfg["work_dir"], out)
