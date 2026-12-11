"""Start the app: `python -m server [--port 8765] [--host 127.0.0.1]`.

The pages show real values of the data (the review page's head and tail), so the default is this machine only
(127.0.0.1): reach it from your own computer through an SSH tunnel (ssh -L 8765:localhost:8765 the-vm).
"""
from __future__ import annotations

import argparse

import uvicorn

ap = argparse.ArgumentParser()
ap.add_argument("--host", default="127.0.0.1", help="127.0.0.1 = this machine only (default); 0.0.0.0 in Docker")
ap.add_argument("--port", type=int, default=8765)
a = ap.parse_args()
print(f"deid-lake-flow on http://localhost:{a.port}  (bound to {a.host})", flush=True)
uvicorn.run("server.main:app", host=a.host, port=a.port, log_level="warning")
