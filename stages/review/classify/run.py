"""Classify job: the review file from the profiles, then decisions.csv lines for the review page."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
import classify  # noqa: E402
import review  # noqa: E402

from deidlake.understand import colevidence  # noqa: E402

rel = colevidence.for_classify(cfg)
print(f"relations: what {len(rel)} columns point to (or are pointed to by)" if rel else "relations: none yet (run Find relations)")
if colevidence.SUMMARY:
    print(colevidence.SUMMARY)
rows = classify.classify(schemas=scope_of(cfg, P), relation_evidence=rel)
review.export()
say("classify")(f"{len(rows)} columns, {sum(r['status'] == 'review' for r in rows)} to review")
