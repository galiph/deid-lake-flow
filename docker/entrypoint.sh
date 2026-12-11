#!/bin/sh
# the app home is /data (a volume): config.yaml, work/, lake/, runs/, secrets/
set -e
mkdir -p /data/runs /data/secrets
chmod 700 /data/secrets
# a licence given as a file (docker compose secret): copied in once
if [ -n "${JSL_LICENSE_FILE:-}" ] && [ -f "$JSL_LICENSE_FILE" ] && [ ! -f /data/secrets/license.json ]; then
  cp "$JSL_LICENSE_FILE" /data/secrets/license.json && chmod 600 /data/secrets/license.json
fi
exec python -m server --host 0.0.0.0 --port "${PORT:-8765}"
