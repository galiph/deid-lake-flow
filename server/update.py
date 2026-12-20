"""The app's own update, from its git repository: what runs (commit), what is new on GitHub (git fetch), and the
update itself: git pull --ff-only, the packages of requirements.lock.txt when it changed (uv, else pip), then the
server starts itself again on the same port (os.execv: same command, same app home).

It changes the code folder only (never the app home: config, secrets, work, lake, runs) and refuses when the code
folder has local changes, when a job is running, or when the history went apart (no fast-forward)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
_cache: dict = {"at": 0.0, "data": None}


def _git(*args: str, timeout: int = 60) -> str:
    r = subprocess.run(["git", "-C", str(APP_DIR), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:400]}")
    return r.stdout.strip()


def _local() -> dict:
    if not (APP_DIR / ".git").exists():
        return {"git": False}
    head = _git("log", "-1", "--format=%h%x09%cI%x09%s")
    h, when, subject = (head.split("\t") + ["", ""])[:3]
    dirty = [l[3:] for l in _git("status", "--porcelain", "--untracked-files=no").splitlines()]
    return {"git": True, "commit": h, "date": when, "subject": subject, "branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": dirty}


def status(fetch: bool = False, force: bool = False) -> dict:
    """the running version; with fetch, what GitHub has that this folder does not (asked at most every 10 minutes,
    always with force: the Check button)"""
    try:
        out = _local()
    except Exception as e:                                       # noqa: BLE001
        return {"git": False, "error": str(e)}
    if not out["git"]:
        return out
    if fetch and (force or time.time() - _cache["at"] > 600):
        try:
            _git("fetch", "--quiet", "origin", timeout=60)
            _cache["error"] = None
        except Exception as e:                                   # noqa: BLE001
            _cache["error"] = str(e)
        _cache["at"] = time.time()
    try:
        up = _git("rev-parse", "--abbrev-ref", "@{upstream}")
        new = _git("log", "--format=%h%x09%cI%x09%s", f"HEAD..{up}")
        out["upstream"] = up
        out["behind"] = [dict(zip(("commit", "date", "subject"), l.split("\t"))) for l in new.splitlines() if l]
        out["ahead"] = int(_git("rev-list", "--count", f"{up}..HEAD") or 0)
    except Exception as e:                                       # noqa: BLE001
        out["upstream"], out["behind"], out["ahead"] = None, [], 0
        out["error"] = str(e)
    out["checked"] = _cache["at"] or None
    if _cache.get("error"):
        out["error"] = _cache["error"]
    return out


def _packages(changed: list[str]) -> str:
    """install the pinned packages again when the lock (or the requirements) changed; packages added by hand (Spark NLP)
    stay"""
    if not {"requirements.lock.txt", "requirements.txt"} & set(changed):
        return "packages: unchanged"
    lock = APP_DIR / ("requirements.lock.txt" if (APP_DIR / "requirements.lock.txt").exists() else "requirements.txt")
    uv = shutil.which("uv") or next((str(p) for p in [Path.home() / ".local/bin/uv"] if p.exists()), None)
    from .sparknlp import uv_system_tls
    cmd = [uv, "pip", "install", *uv_system_tls(uv), "--python", sys.executable, "-r", str(lock)] if uv else \
          [sys.executable, "-m", "pip", "install", "-r", str(lock)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, cwd=APP_DIR)
    if r.returncode != 0:
        raise RuntimeError(f"packages: {(r.stderr or r.stdout).strip()[-800:]}")
    return f"packages: installed from {lock.name}"


def update(running_jobs: list) -> dict:
    """pull, packages, then a restart a moment after the answer is sent"""
    st = status(fetch=True, force=True)
    if not st.get("git"):
        raise RuntimeError("this folder is not a git clone: update it by hand")
    if st["dirty"]:
        raise RuntimeError("the code folder has local changes (" + ", ".join(st["dirty"][:5]) + "): undo them or update by hand")
    if running_jobs:
        raise RuntimeError(f"{len(running_jobs)} job(s) running: wait for them or stop them first")
    if not st.get("behind"):
        return {"updated": False, "message": "already up to date", "commit": st["commit"]}
    old = st["commit"]
    _git("pull", "--ff-only", "--quiet", timeout=180)
    changed = _git("diff", "--name-only", f"{old}..HEAD").splitlines()
    pk = _packages(changed)
    new = _git("log", "-1", "--format=%h")
    _cache["at"] = 0.0
    threading.Thread(target=_restart, daemon=True).start()
    return {"updated": True, "from": old, "to": new, "files": len(changed), "message": f"{old} → {new}, {len(changed)} files; {pk}; restarting"}


def _restart() -> None:
    time.sleep(1.0)                                              # let the answer reach the page
    sys.stdout.flush()
    sys.stderr.flush()
    os.chdir(APP_DIR)
    os.execv(sys.executable, [sys.executable, "-m", "server", *sys.argv[1:]])
