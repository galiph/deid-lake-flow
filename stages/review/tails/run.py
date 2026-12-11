"""Tails job: the rare values of the review columns."""
from deidlake.common import load_job, say

job, P, cfg = load_job()
import review  # noqa: E402

review.tails(every=bool(P.get("every")), restart=bool(P.get("restart")))
say("tails")("done")
