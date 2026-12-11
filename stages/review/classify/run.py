"""Classify job: the review file from the profiles, then decisions.csv lines for the review page."""
from deidlake.common import load_job, say, scope_of

job, P, cfg = load_job()
import classify  # noqa: E402
import review  # noqa: E402

rows = classify.classify(schemas=scope_of(cfg, P))
review.export()
say("classify")(f"{len(rows)} columns, {sum(r['status'] == 'review' for r in rows)} to review")
