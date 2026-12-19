"""Profile job: one profile file per table, counted inside the database (only aggregates and the most frequent values
come back), through the source layer: the same step on every database."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
from deidlake import config as C  # noqa: E402
from deidlake.understand import source  # noqa: E402  (after load_job)

src = source.open_source(cfg)
try:
    scope, rows, restart = scope_of(cfg, P), C.sample_rows(cfg, P.get("sample_rows")), bool(P.get("restart"))
    src.profile(cfg["work_dir"], scope, sample_rows=rows, restart=restart, say=print)
    for kind in ("tail", "longest"):                 # the head is in the profile; these two after it, as config.yaml says
        if cfg["profile"][kind]:
            src.rare(cfg["work_dir"], kind, scope, sample_rows=rows, restart=restart, say=print)
        else:
            print(f"{kind}: off (Config page)")
finally:
    src.close()
say("profile")("done")
