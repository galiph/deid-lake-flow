"""Profile job: one profile file per table, counted inside the database (only aggregates and the most frequent values
come back), through the source layer: the same step on every database."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
from deidlake import config as C  # noqa: E402
from deidlake.understand import source  # noqa: E402  (after load_job)

src = source.open_source(cfg)
try:
    src.profile(cfg["work_dir"], scope_of(cfg, P), sample_rows=C.sample_rows(cfg, P.get("sample_rows")),
                restart=bool(P.get("restart")), say=print)
finally:
    src.close()
say("profile")("done")
