"""
PHI Guard for Classify: does a text hold any PHI? One label per text, from a small model that runs on this machine
(Spark NLP for Healthcare, DecisionModel). It does not say what kind of PHI or where, and it was made for notes: on
short column values its answer is a hint, not a decision.

checker(cfg) gives Classify a function values -> {value: label}, or (None, why) when it is switched off or Spark NLP, its
licence or the model cannot be used: Classify then runs without it. No value and no error text (it could quote a value)
is printed.
"""
import importlib.util
import os
import re
import time
from pathlib import Path

from deidlake import config as C

MODEL = "phi_guard_3m_v0.6_raw"
CORES = 64              # Spark tasks at a time at most: some ten thousand short texts need no more, and the machine is shared
TEXTS_PER_TASK = 50     # few texts go into few tasks
_TAG = re.compile(r"</?[A-Za-z][^<>]*>|<!--.*?-->|<!DOCTYPE[^>]*>", re.S | re.I)


def plain(value):
    """the text as a reader sees it: no HTML tags, no NUL; "" for RTF (its first characters are fonts, not text)"""
    v = value.replace("\x00", "")
    return "" if v.lstrip().startswith("{\\rtf") else " ".join(_TAG.sub(" ", v).split())


def session(cfg):
    """the Spark session of the models that run on this machine; they are kept in <app home>/models"""
    import lake
    sp = cfg.get("spark") or {}
    conf = {**(sp.get("params") or {}), "spark.jsl.settings.pretrained.cache_folder": str(Path(cfg["_home"]) / "models")}
    conf.setdefault("spark.ma" "ster", f"local[{min(CORES, os.cpu_count() or 1)}]")
    spark = lake.start_spark(cfg["license"], memory=sp.get("driver_memory") or None, **conf)
    spark.sparkContext.setLogLevel("OFF")                        # a warning of a task could quote a value
    return spark


def missing(cfg):
    """why the models cannot run here, or an empty text"""
    gone = [m for m in ("pyspark", "sparknlp", "sparknlp_jsl") if importlib.util.find_spec(m) is None]
    if gone:
        return f"{', '.join(gone)} not installed (Config page, Spark NLP for Healthcare)"
    return "" if Path(cfg["license"]).exists() else "no licence (Config page)"


def checker(cfg):
    """(function, "") or (None, why not)"""
    if not C.phi_guard(cfg):
        return None, "switched off (Config page, Classify)"
    if missing(cfg):
        return None, "skipped, " + missing(cfg)
    return (lambda values: _label(cfg, values)), ""


def _label(cfg, values):
    """{value: label}; {} when the session or the model fails"""
    texts = {v: plain(v) for v in values}
    ask, spark, t0 = sorted({t for t in texts.values() if t}), None, time.time()    # each different text once
    if not ask:
        return {}
    try:
        spark = session(cfg)
        from pyspark.ml import Pipeline
        from sparknlp.base import DocumentAssembler
        try:
            from sparknlp_jsl.annotator.classification import DecisionModel
        except ImportError:
            print("PHI Guard: needs Spark NLP for Healthcare 7.0.1 or newer, Classify goes on without it")
            return {}

        df = spark.createDataFrame(list(enumerate(ask)), "id int, text string")
        # spread the texts over the CPUs: a small input makes only a few tasks by itself, and the model then crawls
        df = df.repartition(max(1, min(spark.sparkContext.defaultParallelism, len(ask) // TEXTS_PER_TASK + 1)))
        doc = DocumentAssembler().setInputCol("text").setOutputCol("document")
        guard = DecisionModel.pretrained(MODEL, "en", "clinical/models").setInputCols("document").setOutputCol("out")
        rows = Pipeline(stages=[doc, guard]).fit(df).transform(df).selectExpr("id", "out[0].result AS label").collect()
        print(f"PHI Guard: {len(ask):,} different values read in {time.time() - t0:.0f}s (on this machine)")
        got = {ask[r["id"]]: r["label"] or "UNKNOWN" for r in rows}
        return {v: got[t] for v, t in texts.items() if t in got}
    except Exception as e:                                       # noqa: BLE001 Classify goes on without it
        print(f"PHI Guard: failed ({type(e).__name__}), Classify goes on without it: try Test Spark NLP on the Config page")
        return {}
    finally:
        if spark is not None:
            spark.stop()
