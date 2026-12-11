# Copied from the original flat tool by tools/sync_core.py (patched there): edit the original and sync,
# or note the change in tools/sync_core.py, so that a later sync keeps it.
"""
Double check against maps that were made by hand earlier ("gold" maps).

Usage in a notebook (after classify()):
    from evaluate import compare, adopt
    compare("/path/to/my_project*/**/*.json")    # one or more patterns or files: only a check
    adopt("/path/to/my_project*/**/*.json")      # also USE these maps for their tables

A gold map is a JSON file of the form {TABLE: {column: entity}}; other JSON files are ignored.
Tables are matched by name. Prints counts and the columns that matter most: gold says PHI,
we say not PHI. Every row goes to <work_dir>/mapping/gold_compare.csv (names, no values).
The gold entity per column name is also saved as a suggestion, so the review app shows it
and suggest.learn() / suggest.auto_decide() use it.
"""

import csv
import glob
import json
import os
import re
from collections import Counter, defaultdict

import review
from discover import WORK_DIR

FIELDS = ["verdict", "schema", "table", "column", "gold", "ours", "status", "reason"]


def load_gold(patterns):
    """{TABLE: {column: entity}} merged from every file that looks like a map. Later files win."""
    gold, files = {}, 0
    for pattern in [patterns] if isinstance(patterns, str) else patterns:
        for path in sorted(glob.glob(os.path.expanduser(pattern), recursive=True)):
            try:
                with open(path) as f:
                    data = json.load(f)
            except Exception:
                continue
            if (isinstance(data, dict) and data and all(isinstance(t, dict) and t for t in data.values())
                    and all(isinstance(e, str) for t in data.values() for e in t.values())):
                files += 1
                for table, table_map in data.items():
                    gold.setdefault(table.upper(), {}).update({c.upper(): e.strip().lower() for c, e in table_map.items()})
    print(f"{files} map files, {len(gold)} tables, {sum(len(t) for t in gold.values())} columns in the gold maps")
    return gold


def adopt(patterns, work_dir=WORK_DIR, show=30):
    """
    Use the gold maps as they are: build_map() takes the entity of every column they cover
    from them (your own decision on a column still wins). Columns they do not cover, such
    as new columns, go through the normal review. Also runs compare(), to show where the
    rules would have decided differently. Run it again to pick up changed map files.
    """
    gold = load_gold(patterns)
    with open(review.gold_path(work_dir), "w") as f:
        json.dump(gold, f, indent=1)
    print(f"adopted -> {review.gold_path(work_dir)}\n")
    return compare(patterns, work_dir, show)


def _kind(entity):
    return "date" if entity in ("date", "timestamp") else entity or "none"


def compare(patterns, work_dir=WORK_DIR, show=30):
    """Compare our proposals and decisions with the gold maps. Returns the rows (list of dicts)."""
    gold = load_gold(patterns)
    decisions = {d["column"]: d["decision"] for d in review._read_decisions(work_dir) if d["decision"]}
    rows, by_name, seen = [], defaultdict(Counter), set()
    for r in review.load(work_dir):
        table_map = gold.get(r["table"].upper())
        if table_map is None or r["column"].upper() not in table_map:
            continue
        seen.add((r["table"].upper(), r["column"].upper()))
        raw = table_map[r["column"].upper()] or "none"
        wanted = _kind(raw)
        d = decisions.get(review.decision_name(r, decisions))
        ours = _kind(r["proposed"] if d in (None, "ok") else d)
        if r["status"] == "review" and d is None:
            verdict = "undecided"
        elif ours == wanted:
            verdict = "same"
        elif ours in ("none", "drop") and wanted != "none":
            verdict = "MISSED" if ours == "none" else "dropped"      # gold: PHI, ours: not PHI
        elif wanted == "none":
            verdict = "extra"                                       # we deidentify more than gold
        else:
            verdict = "different"
        by_name[r["column"]][raw] += 1
        rows.append({"verdict": verdict, "schema": r["schema"], "table": r["table"], "column": r["column"],
                     "gold": wanted, "ours": ours, "status": r["status"], "reason": r["reason"]})

    not_ours = sum(len(t) for t in gold.values()) - len(seen)
    counts = Counter(r["verdict"] for r in rows)
    print(f"compared {len(rows)} columns in {len({(r['schema'], r['table']) for r in rows})} tables "
          f"({not_ours} gold columns are not in our catalog)")
    print("result:", dict(counts.most_common()))
    decided = len(rows) - counts["undecided"]
    if decided:
        print(f"agreement on decided columns: {100 * counts['same'] / decided:.1f}%")
    per_table = defaultdict(Counter)
    for r in rows:
        per_table[r["schema"], r["table"]][r["verdict"]] += 1
    order = ["same", "extra", "undecided", "MISSED", "different", "dropped"]
    print(f"\n{'schema.table':<60} {'columns':>7} " + " ".join(f"{v:>9}" for v in order))
    for (schema, table), c in sorted(per_table.items()):
        print(f"{schema + '.' + table:<60} {sum(c.values()):>7} " + " ".join(f"{c[v]:>9}" for v in order))
    ours = {r["table"].upper() for r in rows}
    absent = sorted(t for t in gold if t not in ours)
    if absent:
        print(f"\n{len(absent)} gold tables are not in mapping_review.csv (not profiled or not classified yet): "
              + ", ".join(absent[:show]) + (" ..." if len(absent) > show else ""))

    extra = [r for r in rows if r["verdict"] == "extra"]
    if extra:    # too many to list: say what we add and which rule adds it
        short = lambda r: re.sub(r"\d[\d,]*%?", "N", r["reason"].split(";")[0])[:60]
        print(f"\ngold says not PHI, we deidentify ({len(extra)}), by our entity:", dict(Counter(r["ours"] for r in extra).most_common()))
        for (ours, why), n in Counter((r["ours"], short(r)) for r in extra).most_common(12):
            print(f"  {n:>5}  {ours:<10} {why}")
    for verdict, title in (("MISSED", "gold says PHI, we say not PHI"), ("different", "different entity")):
        some = [r for r in rows if r["verdict"] == verdict]
        if some:
            print(f"\n{title} ({len(some)}), most frequent pairs gold -> ours:",
                  dict(Counter(f"{r['gold']} -> {r['ours']}" for r in some).most_common(8)))
            for r in some[:show]:
                print(f"  {r['table']}.{r['column']}: gold {r['gold']}, ours {r['ours']} ({r['status']}: {r['reason'][:60]})")

    path = os.path.join(work_dir, "mapping", "gold_compare.csv")
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["verdict"] == "same", r["verdict"], r["table"], r["column"])))

    suggestions = review.read_suggestions(work_dir)
    for column, seen_as in by_name.items():
        entity, n = seen_as.most_common(1)[0]
        suggestions.setdefault(column, {})["gold"] = {"entity": entity, "tables": sum(seen_as.values()), "mixed": len({_kind(e) for e in seen_as}) > 1}
    with open(review.suggestions_path(work_dir), "w") as f:
        json.dump(suggestions, f, indent=1)
    print(f"\n-> {path}; gold entities saved as suggestions for {len(by_name)} column names")
    return rows
