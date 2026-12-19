"""Survey job: which databases and schemas the source has, with counts (names and counts only, no table data)."""
import time

from deidlake.common import load_job, say

job, P, cfg = load_job()
from deidlake.understand import source, store  # noqa: E402

src = source.open_source(cfg)
try:
    rows = src.survey(say=say("survey"))
finally:
    src.close()
store.save_survey(cfg["work_dir"], {"made": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": source.kind_of(cfg), "rows": rows})
ok = [r for r in rows if not r["error"]]
say("survey")(f"{len({r['database'] for r in rows})} databases, {len(ok)} schemas, "
              f"{sum(r['tables'] for r in ok)} tables, {sum(r['views'] for r in ok)} views"
              + (f"; no access to {len(rows) - len(ok)}" if len(ok) < len(rows) else ""))
