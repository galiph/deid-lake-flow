# Not copied by tools/sync_core.py: a stand-in for the original tool's tables page module, whose page and run live in
# deidlake/tables.py here. It gives the core modules what they read from it: problems(), which the review page uses to
# mark the columns the last Run of a table found a problem with.
import ast
import re


def problems(res):
    """The columns a run found a problem with, for the review page: [{"column", "kind", "why"}] (no values).
    kind: deid (stopped the deid), check BLOCK / check WARN, not changed, changed without an entity, verify."""
    out = []
    m = re.search(r"(date|age) columns with too many unreadable values \(column: count\): (\{.*?\})", res.get("result") or "")
    if m:
        try:
            for c, n in ast.literal_eval(m.group(2)).items():
                out.append({"column": c, "kind": "deid", "why": f"{n:,} unreadable {m.group(1)}s: deid stops"})
        except (ValueError, SyntaxError):
            pass
    for l in (res.get("check") or {}).get("lines", []):
        out.append({"column": l["column"], "kind": "check " + l["flag"], "why": l["why"]})
    for c in (res.get("compare") or {}).get("columns", []):
        if c.get("flag"):
            out.append({"column": c["column"], "kind": c["flag"].lower(), "why": f"{c['entity']}: {c['changed_pct']}% changed on the sample"})
    for l in (res.get("verify") or {}).get("lines", []):
        if l.get("column") and not l.get("joins_with"):
            out.append({"column": l["column"], "kind": "verify " + l["flag"], "why": l["why"]})
    return out
