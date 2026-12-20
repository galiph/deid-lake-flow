"""Is this machine ready for the app? One line per check, what to do when one fails; nothing is changed.

    python -m deidlake.doctor              # with the Python that will run the app (the one with Spark NLP)
    python -m deidlake.doctor --port 8767  # also: is that port free

Exit code 0 when everything the app needs is there (the licence, the Snowflake settings and the date shift are only
reported: they are set on the Config page after the first start).
"""
from __future__ import annotations

import argparse
import importlib
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
OK, BAD, LATER, INFO = "ok  ", "FAIL", "later", "  - "
failed = 0


def line(state: str, what: str, fix: str = "") -> None:
    global failed
    failed += state == BAD
    print(f"[{state:4}] {what}" + (f"\n         -> {fix}" if fix and state != OK else ""))


def has(module: str) -> str | None:
    try:
        m = importlib.import_module(module)
        return str(getattr(m, "__version__", "") or "yes")
    except Exception:    # noqa: BLE001 (a broken install fails in many ways)
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    py = sys.executable
    print(f"deid-lake-flow check: {APP_DIR}\nPython {sys.version.split()[0]} at {py}\n")

    line(OK if sys.version_info >= (3, 10) else BAD, "Python 3.10 or newer", "run the app with a newer Python (PY=/path/to/python ./run.sh)")

    need = {"fastapi": "fastapi", "uvicorn": "uvicorn", "psutil": "psutil", "yaml": "pyyaml", "pyarrow": "pyarrow",
            "pandas": "pandas", "duckdb": "duckdb", "snowflake.connector": "snowflake-connector-python"}
    missing = [pip for mod, pip in need.items() if not has(mod)]
    for mod in need:
        v = has(mod)
        line(OK if v else BAD, f"{mod} {v or 'missing'}")
    if missing:
        print(f"         -> {py} -m pip install {' '.join(missing)}   (or: -r {APP_DIR / 'requirements.txt'})")

    spark = {m: has(m) for m in ("pyspark", "sparknlp", "sparknlp_jsl")}
    for m, v in spark.items():
        line(OK if v else LATER, f"{m} {v or 'missing'} (text check and deid)", "for the text check (PHI Guard) and the deid, not "
             "for the rest: upload the licence on the Config page, then Install there (or ./setup.sh again)")
    java, jv = shutil.which("java"), ""
    if java:
        r = subprocess.run([java, "-version"], capture_output=True, text=True)
        out = (r.stderr or r.stdout or "").splitlines()
        java = java if r.returncode == 0 else None
        jv = out[0] if out and java else ""
    line(OK if java else LATER, f"java {jv or 'missing'} (Spark: text check and deid)", "install Java 8, 11 or 17 (sudo apt install openjdk-11-jre-headless)")

    home = Path(os.environ.get("DEIDLAKE_HOME") or "~/deid-home").expanduser().resolve()
    inside = home == APP_DIR or APP_DIR in home.parents
    line(OK if not inside else BAD, f"app home (DEIDLAKE_HOME) {home}",
         "unset DEIDLAKE_HOME (default ~/deid-home), or set it outside the code folder: a git pull must never touch your data")
    if home.exists():
        line(OK if os.access(home, os.W_OK) else BAD, "app home can be written", f"chmod u+w {home}")
    else:
        print(f"{INFO}app home does not exist yet: the first start makes it")

    line(OK if (APP_DIR / "web" / "dist" / "index.html").exists() else BAD, "web app built (web/dist)",
         "git checkout -- web/dist (it is in the repository), or build it: BUILD=1 ./run.sh (needs bun or npm)")

    if a.port:
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", a.port))
            free = True
        except OSError:
            free = False
        finally:
            s.close()
        line(OK if free else BAD, f"port {a.port} free", f"another program uses it: PORT=<another> ./run.sh, or stop it (lsof -i :{a.port})")

    cfg_path = home / "config.yaml"
    if cfg_path.exists():
        sys.path.insert(0, str(APP_DIR))
        os.environ["DEIDLAKE_HOME"] = str(home)
        from deidlake import config as C
        cfg = C.load(cfg_path)
        print(f"\nconfig {cfg_path}:")
        for k, when in (("connection", "Config page: Database"), ("license", "text check and deid"), ("shift", "deid only, later")):
            print(f"{INFO}{k}: {'set' if Path(cfg[k]).exists() else f'not set yet ({when})'}")
        print(f"{INFO}source: {(cfg.get('source') or {}).get('kind') or 'snowflake'}; scope: {cfg.get('scope') or 'everything the role sees'}")
    else:
        print(f"\n{INFO}no config.yaml yet: the first start writes {cfg_path}")

    print("\n" + ("ready" if not failed else f"{failed} check(s) failed: fix them, then run this again"))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
