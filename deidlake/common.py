"""Shared by the job scripts (stages/*/*/run.py): read the job, set up the core modules, start Spark."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
from deidlake import config as C  # noqa: E402


def load_job():
    """-> (job dir, params, cfg) of the job this script runs; the core modules can be imported after it"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    job = Path(ap.parse_args().job)
    info = json.loads((job / "job.json").read_text())
    cfg = C.load(info["config"], info.get("pipeline"))
    C.apply(cfg)
    os.environ["DEIDLAKE_JOB_DIR"] = str(job.resolve())
    return job, info["params"], cfg


def scope_of(cfg: dict, P: dict):
    """the tables a job works on: its own `scope` param (YAML / JSON text or dict), else config.yaml scope"""
    s = P.get("scope")
    if isinstance(s, str) and s.strip():
        import yaml
        s = yaml.safe_load(s)
    if s:
        return {k: list(v or []) for k, v in s.items()} if isinstance(s, dict) else list(s)
    return C.scope(cfg)


def start_spark(cfg: dict):
    """Spark NLP for Healthcare session from the licence file in config.yaml (never printed). Runs locally only."""
    lic = Path(cfg["license"])
    if not lic.exists():
        raise SystemExit(f"no Spark NLP for Healthcare licence at {lic}: upload it on the Config page")
    import lake
    return lake.start_spark(str(lic), memory=(cfg.get("spark") or {}).get("driver_memory") or None,
                            **((cfg.get("spark") or {}).get("params") or {}))


def say(step: str):
    """print a result line the job list shows: [<step>] ..."""
    return lambda *a: print(f"[{step}] " + " ".join(str(x) for x in a), flush=True)
