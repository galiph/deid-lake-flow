"""Load config.yaml, resolve its paths, and hand them to the core modules.

Everything the app keeps lives in one folder, the app home: DEIDLAKE_HOME (default: ~/deid-home, made on the first start,
outside the code folder so that a git pull never touches it; /data in
Docker). It holds config.yaml (written from config.default.yaml on the first start), work/ (catalog, profiles, the review
files, maps, check results: names, counts and value samples of the real data, so the home must stay on the machine that
holds the data), lake/ (the deidentified tables), runs/ (one folder per job), secrets/ (licence, Snowflake settings, the
date shift).

The core modules (deidlake/core, the logic of the original tool) read their folders from the environment; apply()
sets it from the config before any of them is imported.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import yaml

APP_DIR = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("DEIDLAKE_HOME") or "~/deid-home").expanduser().resolve()
os.environ["DEIDLAKE_HOME"] = str(HOME)                       # ${DEIDLAKE_HOME} in config values, and for the jobs
DEFAULT_CONFIG = Path(os.environ.get("DEIDLAKE_CONFIG") or HOME / "config.yaml")
TEMPLATE = APP_DIR / "config.default.yaml"
CORE = APP_DIR / "deidlake" / "core"

PATHS = {"work_dir": "work", "lake_dir": "lake", "runs_dir": "runs", "license": "secrets/license.json",
         "connection": "secrets/connection.env", "shift": "secrets/shift.json"}


def _expand(v):
    if isinstance(v, str):
        return os.path.expandvars(v)
    if isinstance(v, dict):
        return {k: _expand(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_expand(x) for x in v]
    return v


def _home_path(v, default: str) -> str:
    p = Path(os.path.expanduser(str(v or default)))
    return str(p if p.is_absolute() else HOME / p)


PIPES = HOME / "pipelines"
PIPE_NAME = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$"


def pipeline_dir(name: str) -> Path:
    import re
    if not re.match(PIPE_NAME, name or "") or name == "default":
        raise ValueError(f"pipeline name {name!r}: letters, digits, - and _, at most 40, not 'default'")
    return PIPES / name


def pipelines(cfg: dict) -> list[dict]:
    """[{name, scope, made, work_dir}]: "default" (config.yaml's scope, the home's work/) first, then pipelines/<name>/"""
    out = [{"name": "default", "scope": cfg.get("_base_scope", cfg.get("scope")) or {}, "made": None,
            "work_dir": cfg.get("_base_work", cfg["work_dir"])}]
    if PIPES.exists():
        for d in sorted(PIPES.iterdir()):
            f = d / "pipeline.yaml"
            if f.exists():
                y = yaml.safe_load(f.read_text()) or {}
                out.append({"name": d.name, "scope": y.get("scope") or {}, "made": y.get("made"), "work_dir": str(d / "work")})
    return out


def create_pipeline(cfg: dict, name: str, scope: dict | None = None) -> dict:
    """a new pipeline: its own scope and work folder; the survey (the databases and schemas the role sees) is copied
    from the default one, so its scope can be chosen at once"""
    import time
    d = pipeline_dir(name)
    if d.exists():
        raise ValueError(f"pipeline {name} exists already")
    (d / "work" / "understand").mkdir(parents=True)
    (d / "pipeline.yaml").write_text(yaml.safe_dump({"scope": scope or {}, "made": time.strftime("%Y-%m-%d %H:%M:%S")}))
    survey = Path(cfg.get("_base_work", cfg["work_dir"])) / "understand" / "survey.json"
    if survey.exists():
        shutil.copy(survey, d / "work" / "understand" / "survey.json")
    return next(p for p in pipelines(cfg) if p["name"] == name)


def load(path: str | Path = DEFAULT_CONFIG, pipeline: str | None = None) -> dict:
    """config.yaml; with a pipeline other than "default", its own work folder and scope (pipelines/<name>/)"""
    cfg = _load(path)
    cfg["_pipeline"] = "default"
    cfg["_base_work"], cfg["_base_scope"] = cfg["work_dir"], cfg["scope"]
    if pipeline and pipeline != "default":
        d = pipeline_dir(pipeline)
        if not (d / "pipeline.yaml").exists():
            raise ValueError(f"no pipeline {pipeline!r}")
        y = yaml.safe_load((d / "pipeline.yaml").read_text()) or {}
        cfg.update(_pipeline=pipeline, work_dir=str(d / "work"), scope=y.get("scope") or {})
    return cfg


def _load(path: str | Path = DEFAULT_CONFIG) -> dict:
    path = Path(path)
    if not path.exists() and TEMPLATE.exists() and path == DEFAULT_CONFIG:
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(TEMPLATE, path)                                # first start on a new machine
    cfg = _expand(yaml.safe_load(path.read_text()) or {})
    cfg["_path"] = str(path.resolve())
    cfg["_home"] = str(HOME)
    for k, d in PATHS.items():
        cfg[k] = _home_path(cfg.get(k), d)
    cfg["python"] = str(cfg.get("python") or sys.executable)
    cfg.setdefault("spark", {})
    cfg.setdefault("scope", {})
    cfg.setdefault("defaults", {})
    prof = cfg.get("profile") if isinstance(cfg.get("profile"), dict) else {}
    cfg["profile"] = {**prof, "sample_rows": int(prof.get("sample_rows", 1_000_000) or 0),
                      "tail": prof.get("tail", True) is not False, "longest": prof.get("longest", True) is not False}
    src = cfg.setdefault("source", {}) or {}
    cfg["source"] = src
    for k in ("path", "url_file"):
        if src.get(k):
            src[k] = _home_path(src[k], src[k])
    src.setdefault("url_file", _home_path(None, "secrets/source.url"))
    return cfg


KINDS = ("snowflake", "sqlalchemy", "duckdb")


def set_pipeline_scope(name: str, scope: dict) -> None:
    f = pipeline_dir(name) / "pipeline.yaml"
    y = yaml.safe_load(f.read_text()) or {}
    y["scope"] = {k: sorted(v or []) for k, v in (scope or {}).items()}
    f.write_text(yaml.safe_dump(y))


def set_source(path: str | Path, kind: str, db_path: str = "") -> None:
    """config.yaml's source: kind (and path for duckdb), changed in its text so the comments stay; the old file is kept
    as config.yaml.bak"""
    import re
    import yaml
    if kind not in KINDS:
        raise ValueError(f"source kind {kind!r}: one of {', '.join(KINDS)}")
    if "\n" in db_path or "#" in db_path:
        raise ValueError("path: one line, no #")
    p = Path(path)
    text = p.read_text() if p.exists() else ""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r"^source:\s*(#.*)?$", l)), None)
    if start is None:
        lines += ["", "# the database to understand and deidentify", "source:"]
        start = len(lines) - 1
    end = start + 1
    while end < len(lines) and (lines[end].startswith((" ", "\t")) or not lines[end].strip()):
        end += 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    block = lines[start + 1:end]

    def put(key, value):
        for i, l in enumerate(block):
            m = re.match(r"^(\s+)" + key + r":\s*(\"[^\"]*\"|'[^']*'|[^#\s]*)(\s*#.*)?$", l)
            if m:
                block[i] = f"{m.group(1)}{key}: {value}{m.group(3) or ''}"
                return
        block.insert(0 if key == "kind" else len(block), f"  {key}: {value}")

    put("kind", kind)
    if kind == "duckdb":
        put("path", json.dumps(db_path))
    new = "\n".join(lines[:start + 1] + block + lines[end:]) + "\n"
    got = (yaml.safe_load(new) or {}).get("source") or {}
    if got.get("kind") != kind or (kind == "duckdb" and got.get("path") != db_path):
        raise ValueError("config.yaml: could not set source: edit it below")
    if p.exists():
        p.with_suffix(".yaml.bak").write_text(text)
    p.write_text(new)


def set_scope(path: str | Path, scope: dict) -> None:
    """config.yaml's scope: (the schemas and tables to work on), the rest of the text kept; config.yaml.bak keeps the
    old one"""
    import re
    if not isinstance(scope, dict) or not all(isinstance(v, list) for v in scope.values()):
        raise ValueError('scope: {"MY_DB.MY_SCHEMA": [] or [tables]}')
    p = Path(path)
    text = p.read_text() if p.exists() else ""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r"^scope:", l)), None)
    block = ["scope: {}"] if not scope else ["scope:"] + [
        f"  {json.dumps(k)}: {json.dumps(sorted(v))}" for k, v in sorted(scope.items())]
    if start is None:
        lines += [""] + block
    else:
        end = start + 1
        while end < len(lines) and lines[end].startswith((" ", "\t")):
            end += 1
        lines[start:end] = block
    new = "\n".join(lines) + "\n"
    got = (yaml.safe_load(new) or {}).get("scope") or {}
    if {k: sorted(v) for k, v in got.items()} != {k: sorted(v) for k, v in scope.items()}:
        raise ValueError("config.yaml: could not set scope: edit it below")
    if p.exists():
        p.with_suffix(".yaml.bak").write_text(text)
    p.write_text(new)


NO_SAMPLE = 10 ** 15     # sample_rows 0: larger than any table, so no table is sampled


def sample_rows(cfg: dict, asked=None) -> int:
    """the rows a profile reads at most per table: a job's own value, else config.yaml profile.sample_rows; 0 = all"""
    n = int(asked) if asked not in (None, "") else int(cfg["profile"]["sample_rows"])
    return NO_SAMPLE if n <= 0 else n


def set_profile(path: str | Path, values: dict) -> None:
    """config.yaml's profile: block (sample_rows, tail, longest), the rest of the text kept; config.yaml.bak keeps the
    old one. values: only the keys to change."""
    import re
    old = (yaml.safe_load(Path(path).read_text()) or {}).get("profile") if Path(path).exists() else None
    old = old if isinstance(old, dict) else {}
    new_vals = {"sample_rows": int(old.get("sample_rows", 1_000_000) or 0),
                "tail": old.get("tail", True) is not False, "longest": old.get("longest", True) is not False}
    for k, v in (values or {}).items():
        if k == "sample_rows":
            n = int(v)
            if n < 0 or (0 < n < 1000):
                raise ValueError("sample rows: 0 (never sample) or at least 1000")
            new_vals[k] = n
        elif k in ("tail", "longest"):
            new_vals[k] = bool(v)
        else:
            raise ValueError(f"profile: no setting {k!r}")
    p = Path(path)
    text = p.read_text() if p.exists() else ""
    lines = text.splitlines()
    block = ["profile:", f"  sample_rows: {new_vals['sample_rows']}",
             f"  tail: {str(new_vals['tail']).lower()}", f"  longest: {str(new_vals['longest']).lower()}"]
    start = next((i for i, l in enumerate(lines) if re.match(r"^profile:", l)), None)
    if start is None:
        lines += [""] + block
    else:
        end = start + 1
        while end < len(lines) and lines[end].startswith((" ", "\t")):
            end += 1
        body = [l for l in lines[start + 1:end] if not re.match(r"^\s+(sample_rows|tail|longest):", l)]
        lines[start:end] = block + body
    new = "\n".join(lines) + "\n"
    got = (yaml.safe_load(new) or {}).get("profile") or {}
    if {k: got.get(k) for k in new_vals} != new_vals:
        raise ValueError("config.yaml: could not set profile: edit it below")
    if p.exists():
        p.with_suffix(".yaml.bak").write_text(text)
    p.write_text(new)


UNDERSTAND_KEYS = {"max_pairs": (int, 1, 10_000_000)}    # what the Config page sets in config.yaml understand:

# Classify: a word of a column name that says the column holds codes (STATUS_CD, ENCOUNTER_TYPE): with few distinct
# values and none written like a person's name, the column is a code, not PHI. config.yaml classify.code_words, set on
# the Config page.
CODE_WORDS = ["CD", "CODE", "TYPE", "STATUS", "FLAG", "IND", "CATEGORY", "CLASS", "LEVEL", "UNIT", "MODE"]


def code_words(cfg: dict) -> list[str]:
    """config.yaml classify.code_words, else CODE_WORDS"""
    w = (cfg.get("classify") or {}).get("code_words")
    return [str(x).strip().upper() for x in w if str(x).strip()] if isinstance(w, list) else list(CODE_WORDS)


def phi_guard(cfg: dict) -> bool:
    """config.yaml classify.phi_guard: Classify asks PHI Guard about the text columns in review (on unless false)"""
    return (cfg.get("classify") or {}).get("phi_guard", True) is not False


def set_classify(path: str | Path, values: dict) -> None:
    """config.yaml's classify: block (code_words, phi_guard), the rest of the text kept; config.yaml.bak keeps the old file"""
    import re
    p = Path(path)
    text = p.read_text() if p.exists() else ""
    c = (yaml.safe_load(text) or {}).get("classify") or {}
    c = dict(c) if isinstance(c, dict) else {}
    for k, v in (values or {}).items():
        if k == "phi_guard":
            c[k] = bool(v)
            continue
        if k != "code_words":
            raise ValueError(f"classify: no setting {k!r}")
        words = [str(x).strip().upper() for x in (v or [])]
        if not all(re.fullmatch(r"[A-Z0-9]+", w) for w in words):
            raise ValueError("code words: letters and digits only, one word each (no _ or spaces)")
        c[k] = sorted(set(words), key=words.index)
    lines = text.splitlines()
    block = ["classify:"] + ["  " + l for l in yaml.safe_dump(c, sort_keys=False, default_flow_style=None, width=1000).splitlines()]
    start = next((i for i, l in enumerate(lines) if re.match(r"^classify:", l)), None)
    if start is None:
        lines += [""] + block
    else:
        end = start + 1
        while end < len(lines) and lines[end].startswith((" ", "\t")):
            end += 1
        lines[start:end] = block
    new = "\n".join(lines) + "\n"
    if ((yaml.safe_load(new) or {}).get("classify") or {}) != c:
        raise ValueError("config.yaml: could not set classify: edit it below")
    if p.exists():
        p.with_suffix(".yaml.bak").write_text(text)
    p.write_text(new)


def set_understand(path: str | Path, values: dict) -> None:
    """config.yaml's understand: block, with the given keys set (the others it holds are kept); config.yaml.bak keeps
    the old file"""
    import re
    p = Path(path)
    text = p.read_text() if p.exists() else ""
    u = (yaml.safe_load(text) or {}).get("understand") or {}
    u = dict(u) if isinstance(u, dict) else {}
    for k, v in (values or {}).items():
        if k not in UNDERSTAND_KEYS:
            raise ValueError(f"understand: no setting {k!r}")
        kind, lo, hi = UNDERSTAND_KEYS[k]
        n = kind(v)
        if not lo <= n <= hi:
            raise ValueError(f"{k}: between {lo:,} and {hi:,}")
        u[k] = n
    lines = text.splitlines()
    block = ["understand:"] + ["  " + l for l in yaml.safe_dump(u, sort_keys=False, default_flow_style=False).splitlines()]
    start = next((i for i, l in enumerate(lines) if re.match(r"^understand:", l)), None)
    if start is None:
        lines += [""] + block
    else:
        end = start + 1
        while end < len(lines) and lines[end].startswith((" ", "\t")):
            end += 1
        lines[start:end] = block
    new = "\n".join(lines) + "\n"
    if ((yaml.safe_load(new) or {}).get("understand") or {}) != u:
        raise ValueError("config.yaml: could not set understand: edit it below")
    if p.exists():
        p.with_suffix(".yaml.bak").write_text(text)
    p.write_text(new)


def apply(cfg: dict) -> None:
    """the core modules' folders from the config (call before importing deidlake.core modules), and core on sys.path:
    the core modules import each other by their flat names (import review), as in the original tool"""
    os.environ["DEID_LAKE_HOME"] = cfg["_home"]
    os.environ["DEID_LAKE_WORK"] = cfg["work_dir"]
    os.environ["DEID_LAKE_OUT"] = cfg["lake_dir"]
    os.environ["DEID_LAKE_SHIFT"] = cfg["shift"]
    os.environ["DEID_LAKE_CONNECTION"] = cfg["connection"]
    if str(CORE) not in sys.path:
        sys.path.insert(0, str(CORE))


def check(cfg: dict) -> list[dict]:
    """the paths of the config and whether they exist (exists None: made when needed)"""
    out = []
    for k in PATHS:
        p = Path(cfg[k])
        out.append({"name": k, "value": str(p), "exists": p.exists() if k in ("license", "connection", "shift") else (p.exists() or None)})
    return out


def scope(cfg: dict) -> dict | None:
    """the tables to work on, from config.yaml scope: {"MY_DB.MY_SCHEMA": ["MY_TABLE", "MY_PREFIX_*"]} (None: everything)"""
    s = cfg.get("scope") or {}
    return {k: list(v or []) for k, v in s.items()} or None
