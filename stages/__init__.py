"""Stage plugins. Every folder stages/<category>/<stage>/ with a stage.yaml is a step of the app:

  stage.yaml    what the app needs to show and start it: label, icon, the settings form (fields), the page's text
  build.py      build(cfg, P) -> (job params, label)  (optional: without it the job gets the form's settings)
  run.py        the job: `python -m stages.<category>.<stage>.run --job <runs/...>` (deidlake.common.load_job)
  progress.py   parse(lines, params, out) (optional): progress bar / result line from the log; without it the last
                "[<step>] ..." line is the result

The categories (order, names) are in stages/groups.yaml. Adding a stage = adding a folder; the server reads them when
it starts. See stages/README.md.
"""
from __future__ import annotations

import importlib
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
FIELD_TYPES = ("text", "int", "float", "select", "textarea", "bool", "table", "scope")


@lru_cache(maxsize=1)
def groups() -> list[dict]:
    g = yaml.safe_load((ROOT / "groups.yaml").read_text()) or {}
    return [{"key": x["key"], "label": x["label"]} for x in g.get("groups") or []]


def _fields(raw: list, where: str) -> list[dict]:
    out = []
    for f in raw or []:
        if not f.get("key"):
            raise ValueError(f"{where}: a field needs a key")
        t = f.get("type", "text")
        if t not in FIELD_TYPES:
            raise ValueError(f"{where}: field {f['key']}: type one of {', '.join(FIELD_TYPES)}")
        out.append({**f, "type": t, "label": f.get("label") or f["key"]})
    return out


@lru_cache(maxsize=1)
def specs() -> dict[str, dict]:
    """stage key -> its spec (stage.yaml + key, group, dir, module), in category order, then `order`, then key"""
    order = {g["key"]: i for i, g in enumerate(groups())}
    found = {}
    for f in sorted(ROOT.glob("*/*/stage.yaml")):
        d = yaml.safe_load(f.read_text()) or {}
        key = str(d.get("key") or f.parent.name)
        where = f"stages/{f.parent.parent.name}/{f.parent.name}/stage.yaml"
        if key in found:
            raise ValueError(f"{where}: stage {key} is defined twice")
        grp = str(d.get("group") or f.parent.parent.name)
        if grp not in order:
            raise ValueError(f"{where}: category {grp!r} is not in stages/groups.yaml")
        found[key] = {**d, "key": key, "group": grp, "label": str(d.get("label") or key), "icon": str(d.get("icon") or "•"),
                      "order": d.get("order", 100), "hidden": bool(d.get("hidden")), "optional": bool(d.get("optional")), "spark": bool(d.get("spark")),
                      "snowflake": bool(d.get("snowflake")), "timing": str(d.get("timing") or "after"), "blurb": str(d.get("blurb") or "").strip(),
                      "fields": _fields(d.get("fields"), where),
                      "dir": f.parent, "module": "stages." + ".".join(f.parent.relative_to(ROOT).parts)}
    return dict(sorted(found.items(), key=lambda kv: (order[kv[1]["group"]], kv[1]["order"], kv[0])))


def spec(key: str) -> dict | None:
    return specs().get(key)


def step_module(step: str) -> str:
    s = spec(step)
    if s is None or not (s["dir"] / "run.py").exists():
        raise ValueError(f"no stage {step}")
    return f"{s['module']}.run"


def progress_module(step: str):
    s = spec(step)
    return importlib.import_module(f"{s['module']}.progress") if s and (s["dir"] / "progress.py").exists() else None


def build(cfg: dict, key: str, P: dict) -> tuple[dict, str]:
    """the form's settings -> (job params, label) through the stage's build.py, else the settings as they are"""
    s = spec(key)
    if s is None:
        raise ValueError(f"no stage {key}")
    if (s["dir"] / "build.py").exists():
        return importlib.import_module(f"{s['module']}.build").build(cfg, P, s)
    params = {f["key"]: P.get(f["key"], f.get("default")) for f in s["fields"]}
    for f in s["fields"]:
        if f.get("required") and params.get(f["key"]) in (None, ""):
            raise ValueError(f"{f['label']}: a value is needed")
    shown = ", ".join(f"{k}={v}" for k, v in params.items() if v not in (None, "", False) and not isinstance(v, (dict, list)))
    sc = params.get("scope")
    if isinstance(sc, dict) and sc:
        picked = " · ".join(k.rpartition(".")[2] + (f" ({len(v)} tables)" if v else "") for k, v in sorted(sc.items()))
        shown = ", ".join(x for x in (shown, f"only {picked}") if x)
    return params, s["label"].lower() + (f" · {shown}" if shown else "")


def public() -> dict:
    """the stages and categories for the UI"""
    keep = ("label", "group", "icon", "blurb", "hidden", "optional", "spark", "snowflake", "fields")
    sp = specs()
    named = [k for k in (yaml.safe_load((ROOT / "groups.yaml").read_text()) or {}).get("flow") or [] if k in sp]
    flow = [k for k in named + [k for k in sp if k not in named] if not sp[k]["hidden"]]
    needs = (yaml.safe_load((ROOT / "groups.yaml").read_text()) or {}).get("needs") or {}
    return {"stages": {k: {x: s[x] for x in keep} for k, s in sp.items()}, "flow": flow,
            "needs": {k: [x for x in v or [] if x in sp] for k, v in needs.items() if k in sp},
            "groups": [{"key": g["key"], "label": g["label"],
                        "stages": [k for k, s in specs().items() if s["group"] == g["key"] and not s["hidden"]]} for g in groups()]}
