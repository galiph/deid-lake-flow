"""Copy the logic modules of the original flat tool into deidlake/core/ and apply this repo's patches.

    python tools/sync_core.py --src /path/to/flat/tool [--names /path/outside/repo/names.re]

The original tool is a folder of flat .py files (served by Python's http.server, HTML in Python strings). Its logic
modules (catalog, profile, classify, review, map, deid, checks) are kept here almost as they are, so improvements made
there can be pulled again with this script. The UI modules of the original (its pages) are not copied: the React app
and the FastAPI server of this repo replace them.

Patches (all regex based, so they hold across versions; each must match, else the script stops):
  * paths come from the environment that deidlake/config.py sets (work dir, lake dir, date shift file)
  * a missing Snowflake driver does not break an import (the review and tables pages run without it)
  * "drop" is never a deid decision: decisions are refused, an old "drop" becomes "masked" in the map,
    and deid stops on a "drop" left in a map (columns are never left out: masked keeps them)
  * site-specific column names in two defaults are replaced by neutral ones

--names: a file of regexes (one per line) that must not appear in the repo; the copied files are scanned with it and
each hit is reported (file:line). The file itself stays outside the repo.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "deidlake" / "core"
# classify is not synced any more: this repo owns it (masking.py, the new evidence); a sync must not overwrite it
MODULES = ["connection", "discover", "profiler", "rules", "review", "unload", "deid", "lake", "handoff",
           "evaluate", "suggest"]

# (module, regex, replacement, flags); every one must match at least once
PATCHES = [
    # ---- paths from the environment (deidlake/config.py sets them before any core import)
    ("discover", r'^WORK_DIR = .*$',
     'WORK_DIR = os.environ.get("DEID_LAKE_WORK") or (os.path.join(ROOT, "work") if ROOT else os.path.expanduser("~/deid_lake/work"))', re.M),
    ("discover", r'^OUT_ROOT = .*$',
     'OUT_ROOT = os.environ.get("DEID_LAKE_OUT") or os.path.join(ROOT or os.path.expanduser("~/deid_lake"), "lake")    # deid output root, see deid_path()', re.M),
    ("deid", r'^SHIFT_FILE = .*$',
     'SHIFT_FILE = os.environ.get("DEID_LAKE_SHIFT") or os.path.join(os.environ.get("DEID_LAKE_HOME") or os.path.dirname(os.path.abspath(__file__)), "shift.json")', re.M),
    # ---- the Snowflake driver only where it is used
    ("discover", r'^import snowflake\.connector$', 'try:\n    import snowflake.connector\nexcept ImportError:    # only the Snowflake steps need it\n    pass', re.M),
    ("profiler", r'^import snowflake\.connector$', 'try:\n    import snowflake.connector\nexcept ImportError:    # only the Snowflake steps need it\n    pass', re.M),
    # ---- never drop a column
    ("review", r'(def save_decision\(.*?\n(?:.*\n)*?    if decision and decision not in ENTITIES \+ \("ok", "none")(, "drop")(\):)',
     r'\1\3', 0),
    ("review", r'^(\s+)tables\[key\]\[r\["column"\]\] = entity$',
     r'\1tables[key][r["column"]] = "masked" if entity == "drop" else entity    # columns are never dropped: masked keeps them', re.M),
    ("deid", r'^(def _columns\(.*\n    """(?:.|\n)*?"""\n)',    # one line or more of docstring
     r'\1    if "drop" in table_map.values() or free_text == "drop":\n'
     r'        raise RuntimeError("a column is mapped to drop: columns are never dropped in deid, decide masked (build the map again)")\n', re.M),
    # ---- neutral defaults
    ("rules", r'^(\s+)\("id", \{"MRN", [^}]*\}, None\),$', r'\1("id", {"MRN", "ACCOUNT", "EMPI", "NO"}, None),', re.M),
    ("review", r'^DOCUMENT_COLUMNS = .*$',
     'DOCUMENT_COLUMNS = "NOTE_TEXT, REPORT_TEXT"    # the columns that hold documents (set yours on the run page)', re.M),
    # ---- IDENTIFIER in a name
    ("rules", r'^    \("id", \{"KEY", [^\n]*\n', r'\g<0>    ("id", {"IDENTIFIER"}, None),    # not IDENTIFIER_TYPE, see NOT_THE_ID' '\n', re.M),
    ("rules", r'^CODE_PARTS = ', 'NOT_THE_ID = {"TYPE", "CODE", "CD", "CDE", "STATUS", "CATEGORY", "CLASS", "NAME", "DESC", "DESCRIPTION", "FLAG", "IND", '
     '"SYSTEM", "SOURCE"}    # with IDENTIFIER: about the identifier\nCODE_PARTS = ', re.M),
    ("rules", r'^        hit = parts & any_of\n', r'\g<0>        if hit == {"IDENTIFIER"} and parts & NOT_THE_ID:' '\n            continue\n', re.M),
    # ---- PHI Guard's counts (written by our classify._guard) for the review page
    ("review", r'^def _shown_reason\(rs\):$',
     '_GUARD = re.compile(r"PHI Guard suspects (\\\\d+) of (\\\\d+) values, (\\\\d+) of (\\\\d+) rare ones")    # written by classify._guard\n\n\n'
     'def guard_of(r):\n'
     '    """What PHI Guard said of the column in one table: [values it suspects, values seen, the same of the rare ones],\n'
     '    or None when it was not asked."""\n'
     '    m = _GUARD.search(r["reason"] or "")\n'
     '    return [int(x) for x in m.groups()] if m else None\n\n\n'
     'def _shown_reason(rs):', re.M),
    ("review", r'^(\s+)"outliers": \[odd\(r\) for r in rs\],$',
     r'\g<0>\n\1"guard": [guard_of(r) for r in rs],    # per table: PHI Guard' "'" r's counts (None = not asked)', re.M),
    # ---- docstrings: no machine-specific paths
    (None, r'/home/[a-z0-9_-]+/deid_lake', '<app>/deidlake/core', 0),
    (None, r'/home/[a-z0-9_-]+/schemas', '<lake_dir>', 0),
    (None, r'/home/[a-z0-9_-]+/', '/path/to/', 0),
]

KEEP = ["explore", "board"]    # our own stand-ins in deidlake/core: never written over

HEADER = ('# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,\n'
          '# or note the change in tools/sync_core.py, so that a later sync keeps it.\n')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="the folder of the original flat .py files")
    ap.add_argument("--names", help="regex file of names that must not appear (kept outside the repo)")
    a = ap.parse_args()
    src = Path(a.src).expanduser()
    assert not set(KEEP) & set(MODULES), "a stand-in of this repo would be written over"
    CORE.mkdir(parents=True, exist_ok=True)
    texts = {m: (src / f"{m}.py").read_text() for m in MODULES}
    for mod, rx, rep, flags in PATCHES:
        hit = 0
        for m in ([mod] if mod else MODULES):
            texts[m], n = re.subn(rx, rep, texts[m], flags=flags)
            hit += n
        if mod and not hit:
            sys.exit(f"patch did not match in {mod}.py: {rx[:80]} (the original changed: update tools/sync_core.py)")
    for m, t in texts.items():
        (CORE / f"{m}.py").write_text(HEADER + t)
        print(f"core/{m}.py  {t.count(chr(10))} lines")
    if a.names:
        pats = [re.compile(x, re.I) for x in Path(a.names).read_text().splitlines() if x.strip()]
        bad = 0
        for m in texts:
            for i, line in enumerate((CORE / f"{m}.py").read_text().splitlines(), 1):
                if any(p.search(line) for p in pats):
                    print(f"  name hit: core/{m}.py:{i}")
                    bad += 1
        print(f"{bad} name hit(s)")


if __name__ == "__main__":
    main()
