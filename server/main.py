"""deid-lake-flow API + web app (FastAPI). One process serves the built React app (web/dist) and the JSON API under /api.

    python -m server --port 8765

Every request reads config.yaml again, so config edits show up without a restart. Jobs run as separate processes
(deidlake/jobs.py), so restarting this server never stops a running job. Nothing here talks to a service outside this
machine except the Snowflake steps (jobs), which read the source tables.
"""
from __future__ import annotations

import contextvars
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import psutil
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
from deidlake import config as C  # noqa: E402
from deidlake import jobs as J  # noqa: E402

C.apply(C.load())                                         # the core modules' folders; core on sys.path
import stages as S  # noqa: E402

from . import jobinfo as JI  # noqa: E402
from . import reviewapi as RV  # noqa: E402
from . import understandapi as UN  # noqa: E402
from . import update as UP  # noqa: E402
from . import sparknlp as SN  # noqa: E402

app = FastAPI(title="deid-lake-flow", docs_url="/api/docs", openapi_url="/api/openapi.json")
CONFIG = os.environ.get("DEIDLAKE_CONFIG", str(C.DEFAULT_CONFIG))
WEB = APP_DIR / "web" / "dist"


PIPELINE = contextvars.ContextVar("pipeline", default="default")


@app.middleware("http")
async def which_pipeline(request: Request, call_next):
    """the pipeline the page works on: the deidlake_pipeline cookie (the top bar sets it), "default" without one"""
    PIPELINE.set(request.cookies.get("deidlake_pipeline") or "default")
    return await call_next(request)


def cfg() -> dict:
    try:
        c = C.load(CONFIG, PIPELINE.get())
    except ValueError as e:                                      # a pipeline that is gone: back to the default
        c = C.load(CONFIG)
        c["_pipeline_error"] = str(e)
    except Exception as e:                                       # noqa: BLE001
        raise HTTPException(500, f"cannot read the config {CONFIG}: {e}")
    C.apply(c)
    return c


def bad(e: Exception, code: int = 400):
    raise HTTPException(code, str(e))


# ---------------------------------------------------------------- machine / config

@app.get("/api/system")
def system():
    vm = psutil.virtual_memory()
    return {"host": socket.gethostname(), "cpus": os.cpu_count(), "cpu_pct": psutil.cpu_percent(None),
            "ram_used_gb": round((vm.total - vm.available) / 2**30, 1), "ram_total_gb": round(vm.total / 2**30, 1),
            "time": time.time()}


def _secret_names(path: Path) -> list[str]:
    """the names in a KEY=value file, never the values"""
    if not path.exists():
        return []
    return [l.split("=", 1)[0].removeprefix("export ").strip() for l in path.read_text().splitlines()
            if "=" in l and not l.lstrip().startswith("#")]


@app.get("/api/config")
def get_config():
    c = cfg()
    lic = Path(c["license"])
    lic_keys = sorted(k for k, v in json.loads(lic.read_text()).items() if v) if lic.exists() else []
    return {"path": c["_path"], "home": c["_home"], "work_dir": c["work_dir"], "lake_dir": c["lake_dir"],
            "runs_dir": c["runs_dir"], "python": c["python"], "check": C.check(c), "scope": c.get("scope") or {}, "profile": c["profile"],
            "understand": {"max_pairs": UN.store.settings(c)["max_pairs"]},
            "classify": {"code_words": C.code_words(c), "default_code_words": C.CODE_WORDS, "phi_guard": C.phi_guard(c)},
            "license": {"path": str(lic), "present": lic.exists(), "keys": lic_keys},
            "connection": {"path": c["connection"], "names": _secret_names(Path(c["connection"]))},
            "shift": {"path": c["shift"], "present": Path(c["shift"]).exists()}, "source": _source(c),
            "raw": Path(c["_path"]).read_text(), "pipeline": c["_pipeline"], "pipeline_error": c.get("_pipeline_error"),
            **S.public()}


@app.put("/api/config/raw")
def put_config(body: dict = Body(...)):
    """{text}: config.yaml as a whole; checked first (YAML, a mapping), the old one kept as config.yaml.bak"""
    import yaml
    text = str(body.get("text") or "")
    try:
        if not isinstance(yaml.safe_load(text) or {}, dict):
            raise ValueError("config.yaml must be a mapping")
    except yaml.YAMLError as e:
        bad(ValueError(f"not YAML: {e}"))
    p = Path(cfg()["_path"])
    p.with_suffix(".yaml.bak").write_text(p.read_text())
    p.write_text(text)
    return get_config()


def _write_secret(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)


def _source(c: dict) -> dict:
    from deidlake.understand import source
    return source.describe(c)


@app.put("/api/config/source")
def put_source(body: dict = Body(...)):
    """{kind, path}: which database the app works on: snowflake (the Snowflake settings), sqlalchemy (a URL: PostgreSQL,
    SQL Server, MySQL, Oracle, ...) or duckdb (a file, path); written into config.yaml"""
    try:
        C.set_source(cfg()["_path"], str(body.get("kind") or ""), str(body.get("path") or "").strip())
    except ValueError as e:
        bad(e)
    return get_config()


@app.get("/api/scope/tables")
def scope_tables():
    """the scope's schemas and, once Discover ran, their tables (names and row counts only): what a job can be kept to"""
    import discover as core
    from deidlake.understand import store
    c = cfg()
    scope = C.scope(c) or {}
    keep = core.selector(scope or None)
    tables, _, _ = store.catalog(c["work_dir"])
    out: dict[str, list] = {k: [] for k in scope}
    for t in tables:
        if keep(t["schema"], t["table"], t["database"]):
            out.setdefault(f"{t['database']}.{t['schema']}", []).append({"table": t["table"], "rows": t.get("rows")})
    return {"schemas": [{"schema": k, "tables": sorted(v, key=lambda x: x["table"])} for k, v in sorted(out.items())],
            "discovered": bool(tables)}


@app.put("/api/config/scope")
def put_scope(body: dict = Body(...)):
    """{scope: {"MY_DB.MY_SCHEMA": []}}: the schemas (and tables) to work on, written into config.yaml"""
    try:
        c = cfg()
        if c["_pipeline"] == "default":
            C.set_scope(c["_path"], body.get("scope") or {})
        else:
            C.set_pipeline_scope(c["_pipeline"], body.get("scope") or {})
    except ValueError as e:
        bad(e)
    return get_config()


@app.put("/api/config/profile")
def put_profile(body: dict = Body(...)):
    """{sample_rows: n, tail: bool, longest: bool} (any of them): the Profile settings, written into config.yaml"""
    try:
        C.set_profile(cfg()["_path"], {k: body[k] for k in ("sample_rows", "tail", "longest") if k in body})
    except (ValueError, TypeError) as e:
        bad(e)
    return get_config()


@app.put("/api/config/understand")
def put_understand(body: dict = Body(...)):
    """{max_pairs: n}: the Find relations settings, written into config.yaml understand:"""
    try:
        C.set_understand(cfg()["_path"], body)
    except (ValueError, TypeError) as e:
        bad(e)
    return get_config()


@app.put("/api/config/classify")
def put_classify(body: dict = Body(...)):
    """{code_words: [...], phi_guard: bool}: the Classify settings, written into config.yaml classify:"""
    try:
        C.set_classify(cfg()["_path"], body)
    except (ValueError, TypeError) as e:
        bad(e)
    return get_config()


@app.post("/api/config/source/test")
def test_source():
    """connect to the chosen database and say what is there (counts and names of the server, never data)"""
    from deidlake.understand import source
    c = cfg()
    t0 = time.time()
    try:
        s = source.open_source(c)
        try:
            msg = s.test()
        finally:
            s.close()
    except Exception as e:                                       # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"[:600]
        if source.kind_of(c) == "snowflake":                    # which settings it had (names only, never values)
            found = sorted(_secret_names(Path(c["connection"])))
            env = sorted(k for k, v in os.environ.items() if k.startswith("SNOWFLAKE_") and v)
            msg += f" | saved settings: {', '.join(found) or 'none'}"
            if env:
                msg += f" | also set in the environment of the app (these win over the saved ones): {', '.join(env)}"
        return {"ok": False, "kind": source.kind_of(c), "message": msg}
    return {"ok": True, "kind": source.kind_of(c), "message": msg, "seconds": round(time.time() - t0, 1)}


@app.put("/api/config/source_url")
def put_source_url(body: dict = Body(...)):
    """{url}: the SQLAlchemy URL of the source (it holds a password): written to source.url_file, never shown again"""
    c = cfg()
    url = str(body.get("url") or "").strip()
    if "://" not in url or "\n" in url:
        bad(ValueError("url: one line, dialect://user:password@host/database"))
    _write_secret(Path(c["source"]["url_file"]), url + "\n")
    return {"message": "saved", "source": _source(c)}


@app.put("/api/config/license")
def put_license(body: dict = Body(...)):
    """{text}: the Spark NLP for Healthcare licence JSON; stored in secrets/ (mode 600), never sent back"""
    try:
        keys = json.loads(str(body.get("text") or ""))
    except ValueError:
        bad(ValueError("the licence must be a JSON file"))
    if not isinstance(keys, dict) or not keys.get("SECRET") or not keys.get("SPARK_NLP_LICENSE"):
        bad(ValueError("the licence JSON needs SECRET and SPARK_NLP_LICENSE"))
    _write_secret(Path(cfg()["license"]), json.dumps(keys))
    return {"ok": True}


@app.put("/api/config/connection")
def put_connection(body: dict = Body(...)):
    """{values: {ACCOUNT: ..., USER: ...}}: the Snowflake settings, written to secrets/connection.env (mode 600).
    An empty value keeps the one already saved; values are never sent back."""
    p = Path(cfg()["connection"])
    old = {}
    if p.exists():
        for l in p.read_text().splitlines():
            if "=" in l and not l.lstrip().startswith("#"):
                k, v = l.split("=", 1)
                old[k.removeprefix("export ").strip()] = v
    for k, v in (body.get("values") or {}).items():
        k = "SNOWFLAKE_" + str(k).upper().removeprefix("SNOWFLAKE_")
        if not k.replace("_", "").isalnum():
            bad(ValueError(f"bad setting name {k}"))
        if str(v).strip():
            old[k] = str(v).strip()
    _write_secret(p, "".join(f"{k}={v}\n" for k, v in old.items()))
    return {"names": list(old)}


@app.put("/api/config/shift")
def put_shift(body: dict = Body(...)):
    """{days, seconds, replace}: the date shift, saved once (secrets/shift.json, mode 600), never sent back"""
    cfg()
    import deid
    try:
        Path(deid.SHIFT_FILE).parent.mkdir(parents=True, exist_ok=True)
        deid.set_shift(int(body["days"]), int(body["seconds"]), replace=bool(body.get("replace")), path=deid.SHIFT_FILE)
    except (KeyError, TypeError, ValueError) as e:
        bad(ValueError(str(e)))
    return {"ok": True}


# ---------------------------------------------------------------- update
@app.get("/api/update")
def update_status(fetch: bool = False, force: bool = False):
    """the running commit; with fetch=1, the commits GitHub has that this folder does not (force=1: ask GitHub now)"""
    return UP.status(fetch=fetch, force=force)


@app.post("/api/update")
def update_now():
    """git pull --ff-only, the pinned packages when they changed, then the server starts again (same port)"""
    try:
        return UP.update(J.running(cfg()))
    except Exception as e:                                       # noqa: BLE001
        bad(e, 409)


# ---------------------------------------------------------------- the machine: doctor, Spark NLP
@app.get("/api/doctor", response_class=PlainTextResponse)
def doctor():
    """python -m deidlake.doctor with the Python of this server: versions, Java, paths; no secret is printed"""
    env = {**os.environ, "DEIDLAKE_HOME": cfg()["_home"]}
    r = subprocess.run([sys.executable, "-m", "deidlake.doctor"], capture_output=True, text=True, timeout=120,
                       cwd=Path(__file__).resolve().parent.parent, env=env)
    return (r.stdout + (r.stderr or "")).rstrip() + "\n"


@app.get("/api/sparknlp")
def sparknlp_status():
    return SN.status(cfg())


@app.post("/api/sparknlp/install")
def sparknlp_install():
    """spark-nlp and spark-nlp-jsl of the licence's versions and pyspark, into this server's Python, in the background"""
    try:
        return SN.install(cfg(), J.running(cfg()))
    except Exception as e:                                       # noqa: BLE001
        bad(e, 409)


# ---------------------------------------------------------------- jobs

@app.get("/api/jobs")
def list_jobs(step: str | None = None, limit: int = 200):
    return JI.all_summaries(cfg(), step, limit)


@app.get("/api/jobs/{name}")
def get_job(name: str, lines: int = Query(400, le=5000)):
    c = cfg()
    try:
        return JI.summary(c, JI.job_dir(c, name), deep=True, lines=lines)
    except FileNotFoundError as e:
        bad(e, 404)


@app.get("/api/times")
def times_overview(limit: int = Query(1000, le=5000)):
    """how long each step took, over all jobs; per job its items (tables, databases, parts) counted and timed"""
    from deidlake import timings as TM
    return TM.overview(cfg(), limit)


@app.get("/api/times/schemas")
def times_by_schema(step: str = "profile"):
    """the tables a step has done (Profile by default), per schema: how many, how long, how many rows"""
    from deidlake import timings as TM
    return TM.by_schema(cfg(), step)


@app.get("/api/times/{name}")
def times_of_job(name: str):
    from deidlake import timings as TM
    c = cfg()
    try:
        return TM.job_times(c, JI.job_dir(c, name), with_items=True)
    except FileNotFoundError as e:
        bad(e, 404)


@app.get("/api/jobs/{name}/log", response_class=PlainTextResponse)
def get_log(name: str):
    c = cfg()
    try:
        p = JI.job_dir(c, name) / "log.txt"
    except FileNotFoundError as e:
        bad(e, 404)
    return p.read_text(errors="replace").replace("\r", "\n") if p.exists() else ""


@app.post("/api/jobs/{name}/stop")
def stop_job(name: str):
    c = cfg()
    try:
        job = JI.job_dir(c, name)
    except FileNotFoundError as e:
        bad(e, 404)
    J.stop(job)
    return JI.summary(c, job)


@app.get("/api/pipelines")
def get_pipelines():
    """every pipeline with its steps in run order: the last job of each, and whether an earlier step ran after it"""
    c = cfg()
    pub = S.public()
    flow, needs = pub["flow"], pub["needs"]
    jobs = [JI.summary(c, j) for j in J.all_jobs(c)[:2000]]
    out = []
    for p in C.pipelines(c):
        last = {}
        for j in jobs:                                           # newest first
            if j["pipeline"] == p["name"] and j["step"] in flow and j["step"] not in last:
                last[j["step"]] = j
        steps = []
        for k in flow:
            j = last.get(k)
            newer = [n for n in needs.get(k, []) if j and j["status"] == "done" and last.get(n)
                     and last[n]["status"] == "done" and (last[n]["started"] or 0) > (j["started"] or 0)]
            steps.append({"stage": k, "job": j, "stale": bool(newer), "newer": newer, "todo": _todo(k, j, p["work_dir"])})
        out.append({"name": p["name"], "scope": p["scope"], "made": p["made"], "steps": steps,
                    "running": sum(1 for s in steps if s["job"] and s["job"]["status"] == "running")})
    return {"pipelines": out, "current": c["_pipeline"]}


def _todo(stage: str, job: dict | None, work_dir: str) -> str | None:
    """a finished step that left work for another run: Find relations over its budget, a Profile with failed tables"""
    if not job or job["status"] != "done":
        return None
    if stage == "relations":
        rel = UN.store.relations(work_dir) or {}
        n = rel.get("skipped") or 0
        return f"{n:,} pairs wait: run again" if n else None
    if stage == "profile":
        import re
        m = re.search(r"'failed':\s*(\d+)", job.get("result") or "")
        return f"{int(m.group(1)):,} tables failed" if m and int(m.group(1)) else None
    return None


@app.post("/api/pipelines")
def post_pipeline(body: dict = Body(...)):
    """{name, scope?}: a new pipeline with its own scope and work folder"""
    try:
        return C.create_pipeline(cfg(), str(body.get("name") or "").strip(), body.get("scope") or {})
    except ValueError as e:
        bad(e)


@app.post("/api/stages/{stage}/start")
def start_stage(stage: str, body: dict = Body(...)):
    """{params: {...}}: start a stage's job"""
    c = cfg()
    try:
        params, label = S.build(c, stage, body.get("params") or {})
    except (ValueError, KeyError) as e:
        bad(e)
    busy = J.running(c, stage, c["_pipeline"])
    if busy and not (S.spec(stage) or {}).get("parallel"):
        bad(ValueError(f"{stage} is running already in pipeline {c['_pipeline']} ({busy[0].name}): wait for it or stop it"), 409)
    return JI.summary(c, J.start(c, stage, params, body.get("label") or label))


# ---------------------------------------------------------------- understand page

@app.get("/api/understand")
def understand():
    try:
        return UN.data(cfg())
    except (OSError, ValueError) as e:
        bad(e)


@app.get("/api/understand/budget")
def understand_budget():
    return UN.budget(cfg())


@app.post("/api/understand/action")
def understand_action(body: dict = Body(...)):
    try:
        return {"message": UN.act(cfg(), body)}
    except (OSError, ValueError, KeyError) as e:
        bad(e)


@app.post("/api/understand/columns")
def understand_columns(body: dict = Body(...)):
    """{tables: ["DB.SCHEMA.TABLE", ...]}: their columns (names, types, counts) for the relations diagram"""
    try:
        return UN.columns(cfg(), [str(t) for t in body.get("tables") or []][:200])
    except (OSError, ValueError) as e:
        bad(e)


@app.post("/api/understand/overlap")
def understand_overlap(body: dict = Body(...)):
    """{child, parent}: [db, schema, table, column] each; the share of the child's values found in the parent"""
    try:
        return UN.overlap(cfg(), body["child"], body["parent"])
    except (OSError, ValueError, KeyError) as e:
        bad(e)
    except Exception as e:                                   # noqa: BLE001 the database's own error, as a message
        bad(ValueError(f"the database said: {str(e)[:300]}"))


# ---------------------------------------------------------------- review page

@app.get("/api/review/items")
def review_items():
    try:
        return RV.items(cfg()["work_dir"])
    except (OSError, ValueError) as e:
        bad(e)


@app.get("/api/review/detail")
def review_detail(column: str, scope: str = ""):
    try:
        return RV.detail(cfg()["work_dir"], column, scope)
    except (OSError, ValueError) as e:
        bad(e)


@app.post("/api/review/action")
def review_action(body: dict = Body(...)):
    """{action: decide | decide_table | decide_tables | decide_proposals | old_approvals | approve | build_map, ...}"""
    try:
        return {"message": RV.decide(cfg()["work_dir"], body)}
    except (OSError, ValueError, KeyError) as e:
        bad(e)


# ---------------------------------------------------------------- tables page

def _running_tables(c: dict) -> dict[str, str]:
    return {(J.info(j).get("params") or {}).get("table", ""): j.name for j in J.running(c, "run_table")}


@app.get("/api/tables")
def tables_page():
    c = cfg()
    from deidlake import tables as T
    try:
        d = T.data(c["work_dir"], _running_tables(c))
    except (OSError, ValueError) as e:
        bad(e)
    import deid
    d.update(license_found=Path(c["license"]).exists(), shift=Path(deid.SHIFT_FILE).exists())
    return d


@app.post("/api/tables/run")
def tables_run(body: dict = Body(...)):
    """{table}: map -> check -> deid -> verify of one table, as a run_table job; one table at a time"""
    c = cfg()
    name = str(body.get("table") or "").strip()
    if name.count(".") < 2:
        bad(ValueError("table: MY_DB.MY_SCHEMA.MY_TABLE"))
    busy = J.running(c, "run_table")
    if busy:
        bad(ValueError(f"{J.info(busy[0])['params'].get('table')} is running: one table at a time (stop it first)"), 409)
    return JI.summary(c, J.start(c, "run_table", {"table": name}, f"run table {name}"))


# ---------------------------------------------------------------- the web app

if (WEB / "assets").exists():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "no such API")
    f = WEB / path
    if path and f.is_file() and WEB in f.resolve().parents:
        return FileResponse(f)
    if (WEB / "index.html").exists():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})
    return PlainTextResponse("the web app is not built: cd web && bun install && bun run build (or ./run.sh)", 503)
