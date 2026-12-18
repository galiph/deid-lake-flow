#!/usr/bin/env bash
# deid-lake-flow: build the web app if needed, then serve the app + API on one port (default 8765, this machine only).
#   ./run.sh                     http://localhost:8765 (from your computer: ssh -L 8765:localhost:8765 <the machine>)
#   PORT=8800 ./run.sh           another port
#   BUILD=1 ./run.sh             build the web app again (bun, else npm); else only when web/dist is missing
#   PY=/path/to/python ./run.sh  another Python (else config.yaml `python:`, else .venv of ./setup.sh, else python3)
#   DEIDLAKE_HOME=/data/deid ./run.sh   keep config, work dir, lake, jobs and secrets there (default: ~/deid-home)
set -euo pipefail
cd "$(dirname "$0")"
CFG="${DEIDLAKE_HOME:-$HOME/deid-home}/config.yaml"
if [ -z "${PY:-}" ] && [ -f "$CFG" ]; then
  PY="$(sed -n 's/^python: *["'"'"']\{0,1\}\([^ #"'"'"']*\).*/\1/p' "$CFG" | head -1)"
fi
if [ -z "${PY:-}" ] && [ -x .venv/bin/python ]; then PY=.venv/bin/python; fi    # made by ./setup.sh
PY="${PY:-python3}"
PORT="${PORT:-8765}"
if [ ! -f web/dist/index.html ] || [ -n "${BUILD:-}" ]; then
  if command -v bun >/dev/null 2>&1 || [ -x "$HOME/.bun/bin/bun" ]; then
    BUN="$(command -v bun || echo "$HOME/.bun/bin/bun")"
    (cd web && "$BUN" install && "$BUN" run build)
  else
    (cd web && npm install --no-audit --no-fund && npm run build)
  fi
fi
exec "$PY" -m server --port "$PORT" "$@"
