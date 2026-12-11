"""Run table job: map -> check -> deid -> verify for one table (the Run button of the Tables page)."""
from deidlake.common import load_job, start_spark

job, P, cfg = load_job()
from deidlake import tables  # noqa: E402  (imports the core modules: after load_job)

name = P["table"].strip()
result = tables.run_table(name, cfg["work_dir"], cfg["license"], lambda: start_spark(cfg),
                          say=lambda line: print(line, flush=True))
print(f"[run_table] {name}: {result}", flush=True)
raise SystemExit(0 if result == "ok" else 1)
