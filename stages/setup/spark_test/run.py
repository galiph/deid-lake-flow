"""Spark NLP test job: a session with the licence, the models downloaded into <app home>/models, each tried on two
made-up sentences. Nothing of the database is read."""
import os
import sys
import time
from pathlib import Path

from deidlake.common import load_job, say

job, P, cfg = load_job()
out = say("spark_test")
models_dir = Path(cfg["_home"]) / "models"
models_dir.mkdir(parents=True, exist_ok=True)
lic = Path(cfg["license"])
if not lic.exists():
    raise SystemExit("no licence: upload it on the Config page")

t0 = time.time()
import lake  # noqa: E402  (deidlake/core, on the path after load_job)

sp = cfg.get("spark") or {}
conf = {**(sp.get("params") or {}), "spark.jsl.settings.pretrained.cache_folder": str(models_dir)}
spark = lake.start_spark(str(lic), memory=sp.get("driver_memory") or "8G", **conf)
import sparknlp  # noqa: E402
import sparknlp_jsl  # noqa: E402

print(f"Python {sys.version.split()[0]}, Java home {os.environ.get('JAVA_HOME') or '(from the PATH)'}")
print(f"session up in {time.time() - t0:.0f}s: Spark {spark.version}, Spark NLP {sparknlp.version()}, "
      f"Spark NLP for Healthcare {sparknlp_jsl.version()}; models go to {models_dir}")

from pyspark.ml import Pipeline  # noqa: E402
from sparknlp.base import DocumentAssembler  # noqa: E402

# made up for the test, no real person
SENTENCES = [("masked", "[NAME] was seen at [HOSPITAL] on [DATE]."),
             ("with a name", "Patient John Doe, born 01/02/1960, called from 555-0100.")]
df = spark.createDataFrame(SENTENCES, ["case", "text"])
doc = DocumentAssembler().setInputCol("text").setOutputCol("document")

ok = 0
names = [m.strip() for m in str(P.get("models") or "phi_guard_3m_v0.6_raw").split(",") if m.strip()]
for name in names:
    t = time.time()
    try:
        if name.startswith("phi_guard"):
            from sparknlp_jsl.annotator.classification import DecisionModel
            model = DecisionModel.pretrained(name, "en", "clinical/models").setInputCols("document").setOutputCol("out")
        else:
            raise SystemExit(f"{name}: only the PHI Guard models are known to this test for now")
        print(f"{name}: downloaded or found in {time.time() - t:.0f}s")
        rows = Pipeline(stages=[doc, model]).fit(df).transform(df).selectExpr(
            "case", "out[0].result AS label", "out[0].metadata.status AS status").collect()
        for r in rows:
            print(f"  {r['case']:12} -> {r['label']} ({r['status']})")
        ok += 1
    except Exception as e:                                       # noqa: BLE001
        print(f"{name}: failed: {type(e).__name__}: {str(e)[:600]}")

folders = sorted(p.name for p in models_dir.iterdir() if p.is_dir())
out(f"{ok} of {len(names)} models work; Spark NLP for Healthcare {sparknlp_jsl.version()}; {len(folders)} model folders in "
    f"{models_dir}; {time.time() - t0:.0f}s")
spark.stop()
if ok < len(names):
    raise SystemExit(1)
