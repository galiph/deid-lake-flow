"""Background jobs: each step runs as `python -m <its module> --job <dir>` (a stage's run.py, stages/) in its own
process group, so it keeps running when the browser closes or the server restarts, and can be stopped from the UI.

A job folder `runs/<time>_<step>/` holds job.json (step, params, config, pid), log.txt, times.tsv (when each step line
came: deidlake/stamp.py, read by deidlake/timings.py), and exit_code when it ends.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import time
from pathlib import Path

from .config import APP_DIR

NOISE = re.compile(r"^\[progress\]|\d+%\||it/s\]|s/it\]|\[Stage \d|WARN |Ivy Default|confs: |artifacts copied|"
                   r"^Setting default log level|^To adjust logging level|^\s*-{5,}|^\s*\|")
KEEP = re.compile(r"UNRESOLVED|Exception in thread|JAVA_HOME|java: (command )?not found", re.I)


def start(cfg: dict, step: str, params: dict, label: str = "") -> Path:
    runs = Path(cfg["runs_dir"]); runs.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i in range(1, 27):                                   # two jobs in the same second: ..._step, ...b_step, ...
        job = runs / (f"{stamp}_{step}" if i == 1 else f"{stamp}{chr(96 + i)}_{step}")
        try:
            job.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError(f"too many {step} jobs started in one second")
    info = {"step": step, "label": label, "params": params, "config": cfg["_path"], "started": time.time(),
            "pipeline": cfg.get("_pipeline") or "default"}
    (job / "job.json").write_text(json.dumps(info, indent=1, default=str))
    q = shlex.quote
    import stages as REG
    # the output goes through deidlake/stamp.py: log.txt as it is, and times.tsv (when each step line came)
    inner = (f"echo $$ > {q(str(job / 'pid'))}; {q(cfg['python'])} -u -m {REG.step_module(step)} --job {q(str(job))} "
             f"2>&1 | {q(cfg['python'])} -u -m deidlake.stamp {q(str(job))}; "
             f"echo ${{PIPESTATUS[0]}} > {q(str(job / 'exit_code'))}")
    # detached: a helper shell starts the job in its own session and exits at once, so the job is no child of this
    # server (stopping or restarting the server never takes a running job with it). setsid is not on every system: python's
    # start_new_session gives the same.
    subprocess.Popen(["bash", "-c", inner], cwd=APP_DIR, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = None
    for _ in range(200):                                     # the job's own shell writes its pid (up to ~10 s)
        t = (job / "pid").read_text().strip() if (job / "pid").exists() else ""
        if t.isdigit():
            pid = int(t)
            break
        time.sleep(0.05)
    info["pid"] = pid if pid is not None else -1
    tmp = job / "job.json.tmp"                               # swapped in whole: the job may be reading job.json now
    tmp.write_text(json.dumps(info, indent=1, default=str))
    tmp.replace(job / "job.json")
    return job


def info(job: Path) -> dict:
    return json.loads((job / "job.json").read_text())


def _pid(job: Path) -> int:
    pid = int(info(job).get("pid") or -1)
    if pid <= 0 and (job / "pid").exists():
        t = (job / "pid").read_text().strip()
        pid = int(t) if t.isdigit() else -1
    return pid


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except Exception:                                        # noqa: BLE001  (no such process, or no psutil)
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


def status(job: Path) -> str:
    """running / done / failed / stopped"""
    if (job / "exit_code").exists():
        code = (job / "exit_code").read_text().strip()
        return "done" if code == "0" else "failed"
    if (job / "stopped").exists():
        return "stopped"
    return "running" if _alive(_pid(job)) else "stopped"


def stop(job: Path) -> None:
    pid = _pid(job)
    if pid > 0 and _alive(pid):
        try:
            import psutil
            kids = psutil.Process(pid).children(recursive=True)   # Spark and its Python workers leave the group
        except Exception:                                    # noqa: BLE001
            kids = []
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        for k in kids:
            try:
                k.terminate()
            except Exception:                                # noqa: BLE001
                pass
    (job / "stopped").write_text(time.strftime("%Y-%m-%d %H:%M:%S"))


def tail(job: Path, n: int = 200) -> str:
    log = job / "log.txt"
    if not log.exists():
        return ""
    lines = [l for l in log.read_text(errors="replace").replace("\r", "\n").splitlines()
             if l.strip() and (not NOISE.search(l) or KEEP.search(l))]
    return "\n".join(lines[-n:])


def duration(job: Path) -> float:
    i = info(job)
    end = (job / "exit_code").stat().st_mtime if (job / "exit_code").exists() else \
        (job / "stopped").stat().st_mtime if (job / "stopped").exists() else time.time()
    return end - i["started"]


def all_jobs(cfg: dict, step: str | None = None) -> list[Path]:
    runs = Path(cfg["runs_dir"])
    if not runs.exists():
        return []
    jobs = [d for d in runs.iterdir() if not d.name.startswith(".") and (d / "job.json").exists()]
    if step:
        jobs = [d for d in jobs if d.name.endswith("_" + step)]
    return sorted(jobs, reverse=True)


def pipeline_of(job: Path) -> str:
    return info(job).get("pipeline") or "default"


def running(cfg: dict, step: str | None = None, pipeline: str | None = None) -> list[Path]:
    """the running jobs (of one pipeline when given)"""
    return [j for j in all_jobs(cfg, step) if status(j) == "running" and (pipeline is None or pipeline_of(j) == pipeline)]
