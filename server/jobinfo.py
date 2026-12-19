"""A job's summary for the UI: status, progress, result, error, and its log (deep)."""
from __future__ import annotations

from pathlib import Path

from deidlake import jobs as J
from deidlake import progress as PR


def job_dir(cfg: dict, name: str) -> Path:
    p = Path(cfg["runs_dir"]) / name
    if "/" in name or name.startswith(".") or not (p / "job.json").exists():
        raise FileNotFoundError(name)
    return p


def summary(cfg: dict, job: Path, deep: bool = False, lines: int = 200) -> dict:
    i = J.info(job)
    log = (job / "log.txt").read_text(errors="replace") if (job / "log.txt").exists() else ""
    st = J.status(job)
    p = PR.parse(i["step"], log, i.get("params"))
    out = {"name": job.name, "step": i["step"], "pipeline": i.get("pipeline") or "default", "label": i.get("label") or "", "params": i.get("params") or {},
           "status": st, "started": i.get("started"), "duration": J.duration(job), "progress": p["progress"],
           "result": p["result"], "error": p["error"] if st == "failed" else None}
    if deep:
        out["log"] = J.tail(job, lines)
    return out


def all_summaries(cfg: dict, step: str | None = None, limit: int = 200) -> list[dict]:
    return [summary(cfg, j) for j in J.all_jobs(cfg, step)[:limit]]
