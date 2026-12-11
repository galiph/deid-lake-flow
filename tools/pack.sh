#!/usr/bin/env bash
# A bundle for a machine without internet: the committed code (git archive, so nothing local such as config.yaml,
# secrets/, work/ or runs/ goes in) plus the built web app. -> deid-lake-flow-<commit>.tar.gz in this folder.
#   tools/pack.sh            build web/dist if missing, then pack
#   BUILD=1 tools/pack.sh    build web/dist again first
set -euo pipefail
cd "$(dirname "$0")/.."
if [ ! -f web/dist/index.html ] || [ -n "${BUILD:-}" ]; then
  if command -v bun >/dev/null 2>&1; then (cd web && bun install && bun run build)
  else (cd web && npm install --no-audit --no-fund && npm run build); fi
fi
rev="$(git rev-parse --short HEAD)"
out="deid-lake-flow-$rev.tar.gz"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git archive --format=tar --prefix=deid-lake-flow/ HEAD | tar -x -C "$tmp"
cp -R web/dist "$tmp/deid-lake-flow/web/dist"
tar -czf "$out" -C "$tmp" deid-lake-flow
echo "$out: the code of $rev and the built web app; on the other machine: tar -xzf $out && cd deid-lake-flow && ./run.sh"
