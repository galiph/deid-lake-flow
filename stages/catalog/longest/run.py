"""Longest values job: the longest values of the text columns of the scope's columns, through the source layer (every database)."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
from deidlake import config as C  # noqa: E402
from deidlake.understand import source  # noqa: E402  (after load_job)

src = source.open_source(cfg)
try:
    src.rare(cfg["work_dir"], "longest", scope_of(cfg, P), n=int(P.get("n") or 20), sample_rows=C.sample_rows(cfg),
             restart=bool(P.get("restart")), only_review=bool(P.get("only_review")), say=print)
finally:
    src.close()
say("longest")("done")
