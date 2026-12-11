"""Deid job: the mapped tables into the lake (Spark NLP for Healthcare, locally)."""
from deidlake.common import load_job, say, scope_of, start_spark

job, P, cfg = load_job()
import deid  # noqa: E402

spark = start_spark(cfg)
counts = deid.deid(spark, schemas=scope_of(cfg, P), restart=bool(P.get("restart")))
say("deid")(str(counts))
