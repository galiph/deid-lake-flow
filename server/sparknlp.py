"""Spark NLP for Healthcare from the Config page: what is installed (pyspark, spark-nlp, spark-nlp-jsl, Java), what the
licence asks for (its versions, never its secret), and the install itself: the same packages as ./setup.sh, into the
Python that runs this server, in the background, with a log the page reads (the secret is cut out of every line).

The server itself never imports Spark: jobs are separate processes, so what is installed here is used by the next job
without a restart."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from importlib import metadata
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
PYSPARK = os.environ.get("PYSPARK") or "pyspark==3.5.*"
PACKAGES = {"pyspark": "pyspark", "spark-nlp": "sparknlp", "spark-nlp-jsl": "sparknlp_jsl"}
_state: dict = {"running": False, "started": None, "ended": None, "ok": None, "log": None}
_lock = threading.Lock()


def _version(dist: str) -> str | None:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return None


def _java() -> str | None:
    java = shutil.which("java")
    if not java:
        return None
    try:
        r = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=20)
    except Exception:                                            # noqa: BLE001
        return None
    out = (r.stderr or r.stdout or "").splitlines()
    return out[0].strip() if r.returncode == 0 and out else None


def _licence(path: Path) -> dict:
    if not path.exists():
        return {"present": False}
    try:
        d = json.loads(path.read_text())
    except ValueError:
        return {"present": True, "error": "not a JSON file"}
    return {"present": True, "jsl_version": d.get("JSL_VERSION") or None, "public_version": d.get("PUBLIC_VERSION") or None,
            "has_secret": bool(d.get("SECRET"))}


def uv_system_tls(uv: str) -> list[str]:
    """the flag that makes uv trust the machine's certificate store (a company proxy's own certificate is there, not in
    uv's built-in list); its name changed between uv versions, so it is read from uv's help"""
    try:
        h = subprocess.run([uv, "pip", "install", "--help"], capture_output=True, text=True, timeout=30).stdout
    except Exception:                                            # noqa: BLE001
        return []
    for flag, args in (("--tls-ca-store", ["--tls-ca-store", "system"]), ("--system-certs", ["--system-certs"]), ("--native-tls", ["--native-tls"])):
        if flag in h:
            return args
    return []


def _log_path(home: str) -> Path:
    return Path(home) / "logs" / "sparknlp-install.log"


def status(cfg: dict) -> dict:
    lic = _licence(Path(cfg["license"]))
    installed = {name: _version(name) for name in PACKAGES}
    want = {"spark-nlp": lic.get("public_version"), "spark-nlp-jsl": lic.get("jsl_version")}
    matches = all(installed[k] and (not v or installed[k] == v) for k, v in want.items()) and bool(installed["pyspark"])
    log = _log_path(cfg["_home"])
    tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-60:] if log.exists() else []
    return {"python": sys.executable, "installed": installed, "java": _java(), "licence": lic, "ready": matches,
            "pyspark_spec": PYSPARK, "install": {k: _state[k] for k in ("running", "started", "ended", "ok")}, "log": tail}


def install(cfg: dict, running_jobs: list) -> dict:
    """pip install spark-nlp / spark-nlp-jsl of the licence's versions and pyspark, in the background"""
    lic_path = Path(cfg["license"])
    lic = _licence(lic_path)
    if not lic["present"]:
        raise RuntimeError("no licence yet: upload it first")
    d = json.loads(lic_path.read_text())
    secret, pub, jsl = d.get("SECRET"), d.get("PUBLIC_VERSION"), d.get("JSL_VERSION")
    if not (secret and pub and jsl):
        raise RuntimeError("the licence has no SECRET, PUBLIC_VERSION or JSL_VERSION: is it the Spark NLP for Healthcare licence JSON?")
    if running_jobs:
        raise RuntimeError(f"{len(running_jobs)} job(s) running: wait for them or stop them first (they use these packages)")
    with _lock:
        if _state["running"]:
            raise RuntimeError("the install is already running")
        _state.update(running=True, started=time.time(), ended=None, ok=None)
    pkgs = [f"spark-nlp=={pub}", f"spark-nlp-jsl=={jsl}", PYSPARK]
    lock = APP_DIR / "requirements.lock.txt"
    uv = shutil.which("uv") or next((str(p) for p in [Path.home() / ".local/bin/uv"] if p.exists()), None)
    index = f"https://pypi.johnsnowlabs.com/{secret}"
    con = ["-c", str(lock)] if lock.exists() else []
    if uv:
        # two steps: uv stops at an index that answers 403 (the licence index does for packages it does not hold, such
        # as spark-nlp), so the public packages come from PyPI alone, then spark-nlp-jsl from the licence index alone
        # (--no-deps: what it needs, spark-nlp and pyspark, is there by then)
        base = [uv, "pip", "install", *uv_system_tls(uv), "--python", sys.executable]
        steps = [("spark-nlp and pyspark from PyPI", [*base, *con, f"spark-nlp=={pub}", PYSPARK], {}),
                 ("spark-nlp-jsl from the licence index", [*base, "--no-deps", "--index-url", index, f"spark-nlp-jsl=={jsl}"], {})]
    else:
        steps = [("all from PyPI and the licence index", [sys.executable, "-m", "pip", "install", "--extra-index-url", index, *con, *pkgs], {})]
    log = _log_path(cfg["_home"])
    log.parent.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_run, args=(steps, log, secret, pkgs), daemon=True).start()
    return {"started": True, "packages": pkgs}


def _run(steps: list[tuple[str, list[str], dict]], log: Path, secret: str, pkgs: list[str]) -> None:
    ok = False
    with log.open("w", encoding="utf-8", errors="replace") as f:
        def w(line: str) -> None:
            f.write(line.replace(secret, "***").rstrip("\n") + "\n")
            f.flush()
        w(f"{time.strftime('%Y-%m-%d %H:%M:%S')} install into {sys.executable}: {', '.join(pkgs)}")
        try:
            for what, cmd, extra in steps:
                w(f"== {what}")
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                     env={**os.environ, **extra, "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8"}, cwd=APP_DIR)
                for line in p.stdout:                            # type: ignore[union-attr]
                    w(line)
                ok = p.wait() == 0
                if not ok:
                    w(f"{time.strftime('%Y-%m-%d %H:%M:%S')} failed (exit {p.returncode})" +
                      ("; a 403 here means the licence's SECRET is not accepted for this version" if "licence" in what else ""))
                    break
            if ok:
                w(f"{time.strftime('%Y-%m-%d %H:%M:%S')} done")
        except Exception as e:                                   # noqa: BLE001
            w(f"failed: {type(e).__name__}: {e}")
    _state.update(running=False, ended=time.time(), ok=ok)
