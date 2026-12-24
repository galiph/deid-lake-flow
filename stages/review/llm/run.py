"""Language model job: a suggestion for every column that still waits for a decision (core suggest.llm, the John Snow
Labs model inside the Spark session). It decides nothing. The log holds counts and entities: no value, no column name."""
import re
from collections import Counter

from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
import review  # noqa: E402
import suggest  # noqa: E402
from discover import selector  # noqa: E402

from deidlake.understand import phiguard  # noqa: E402

LINE = re.compile(r"\[(\d+)/(\d+)\] .*?: (?:failed: .*|(\w+) \([\d.]+\))  (\d+)s", re.S)
out, answers = say("llm"), Counter()


def quiet(line):
    """suggest's progress line without the column name and without an error's text (it can quote a value)"""
    m = LINE.fullmatch(line)
    if m:
        i, n, entity, took = m.groups()
        answers[entity or "no answer"] += 1
        out(f"{i}/{n} {entity or 'no answer'}, {took}s")
    elif not line.startswith("  set"):
        print(re.sub(r"^only the schemas \[.*?\]: ", "", line), flush=True)


def tables_with_rows(keep):
    """{DB.SCHEMA: [tables]} of the chosen tables where a column waits and this copy has values to show"""
    found = {}
    for r in review.load():
        if r["status"] == "review" and r["evidence"] != "empty" and keep(r["schema"], r["table"], r["database"]):
            found.setdefault(f"{r['database']}.{r['schema']}", set()).add(r["table"])
    return {k: sorted(v) for k, v in found.items()}


def spread(items, keep, answered=()):
    """the items with the waiting, unanswered columns first, one of each table, then a second one of each, ...: the first n
    of them show different tables, not n alike columns of one. keep: the tables of this run"""
    used, rank = Counter(), {}
    for it in items:
        homes = [review._table_key(t) for t in it["tables"] if keep(t["schema"], t["table"], t["database"])]
        if homes and it["status"] == "review" and not it["decision"] and it["column"] not in answered:
            home = min(homes, key=lambda t: used[t])
            rank[it["column"]] = used[home]
            used[home] += 1
    return sorted(items, key=lambda it: rank.get(it["column"], len(items)))


if __name__ == "__main__":
    why = phiguard.missing(cfg)
    if why:
        raise SystemExit(f"the language model cannot run: {why}")
    scope = tables_with_rows(selector(scope_of(cfg, P)))
    if not scope:
        out("no column waits for a decision")
        raise SystemExit(0)
    keep, again, contexts = selector(scope), bool(P.get("restart")), suggest.contexts
    answered = () if again else {c for c, s in review.read_suggestions().items() if "llm" in s}

    suggest.contexts = lambda *a, **k: spread(contexts(*a, **k), keep, answered)    # the order suggest.llm asks in
    spark = phiguard.session(cfg)
    try:
        suggest.llm(api="jsl", spark=spark, every=False, schemas=scope, limit=int(P["limit"]) if P.get("limit") else None,
                    restart=again, say=quiet)
    finally:
        spark.stop()
    out(f"{sum(answers.values())} columns asked: {dict(answers.most_common())}")
