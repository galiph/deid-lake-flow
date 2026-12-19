"""Tee of a job's output: every line goes to log.txt unchanged; a line that marks a step ("[...] ..." or "i/n ...")
also goes to times.tsv with the seconds since the job started, so the Times page can tell how long each step and each
table took. Runs as `<job> 2>&1 | python -m deidlake.stamp <job dir>` (deidlake/jobs.py)."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

MARK = re.compile(r"^\s*(\[[^\]\n]*\]|\d+/\d+\b)")


def main(job: Path) -> None:
    try:
        t0 = float(json.loads((job / "job.json").read_text())["started"])
    except Exception:                                        # noqa: BLE001
        t0 = time.time()
    with open(job / "log.txt", "a", buffering=1, errors="replace") as log, \
            open(job / "times.tsv", "a", buffering=1) as times:
        for raw in iter(sys.stdin.buffer.readline, b""):
            line = raw.decode("utf-8", "replace")
            log.write(line)
            last = line.replace("\r", "\n").rstrip("\n").rsplit("\n", 1)[-1]
            if MARK.match(last):
                times.write(f"{time.time() - t0:.2f}\t{last.strip()[:300]}\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
