#!/usr/bin/env bash
# deid-lake-flow: the app's own Python environment in .venv (uv), then the machine check. Run it again at any time:
# after the licence is uploaded (to add Spark NLP for Healthcare), after a git pull (a package may have changed).
#
#   ./setup.sh                        Python 3.10 + the app's packages (requirements.lock.txt) + Spark NLP for
#                                     Healthcare of the licence's versions, when the licence is there
#   ./setup.sh --no-spark             the app's packages only
#   LICENSE=/path/license.json ./setup.sh     another licence file (default: the one config.yaml names,
#                                     ~/deid-home/secrets/license.json, uploaded on the Config page)
#   PYSPARK="pyspark==3.4.*" ./setup.sh       another Spark (default pyspark==3.5.*)
#
# .venv is in the code folder and not in git: a git pull leaves it alone. Java is not installed here (Spark needs it:
# the check at the end says so). The licence's secret is never printed.
set -euo pipefail
cd "$(dirname "$0")"
[ -x "$HOME/.local/bin/uv" ] && PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "uv is not installed. Install it once (it goes to ~/.local/bin):"
  echo "    curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "then open a new shell and run ./setup.sh again."
  exit 1
fi

# trust the machine's certificate store too (a company proxy's certificate is there, not in uv's own list); the
# flag's name depends on the uv version
TLS=()
H="$(uv pip install --help 2>/dev/null || true)"
if grep -q -- "--tls-ca-store" <<<"$H"; then TLS=(--tls-ca-store system)
elif grep -q -- "--system-certs" <<<"$H"; then TLS=(--system-certs)
elif grep -q -- "--native-tls" <<<"$H"; then TLS=(--native-tls); fi

echo "== Python 3.10 and .venv"
uv python install 3.10
[ -x .venv/bin/python ] || uv venv --python 3.10 .venv
PY=.venv/bin/python

echo "== the app's packages"
uv pip install ${TLS[@]+"${TLS[@]}"} --python "$PY" -r requirements.lock.txt

echo "== Spark NLP for Healthcare"
if [ "${1:-}" = "--no-spark" ]; then
  echo "skipped (--no-spark)"
else
  LIC="${LICENSE:-$("$PY" -c 'from deidlake import config as C; print(C.load()["license"])')}"
  if [ ! -f "$LIC" ]; then
    echo "skipped: no licence yet ($LIC). Not needed to explore the database; for the deid, upload it on the Config page"
    echo "(Later: deid), then run ./setup.sh again"
  else
    k() { "$PY" -c "import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2]) or '')" "$LIC" "$1"; }
    S="$(k SECRET)"; PUB="$(k PUBLIC_VERSION)"; JSL="$(k JSL_VERSION)"
    if [ -z "$S" ] || [ -z "$PUB" ] || [ -z "$JSL" ]; then
      echo "the licence $LIC has no SECRET, PUBLIC_VERSION or JSL_VERSION: is it the Spark NLP for Healthcare licence JSON?"
      exit 1
    fi
    echo "spark-nlp $PUB, spark-nlp-jsl $JSL, ${PYSPARK:-pyspark==3.5.*}"
    # two steps: uv stops at an index that answers 403 (the licence index does for spark-nlp, which it does not hold)
    uv pip install ${TLS[@]+"${TLS[@]}"} --python "$PY" -c requirements.lock.txt "spark-nlp==$PUB" "${PYSPARK:-pyspark==3.5.*}"
    uv pip install ${TLS[@]+"${TLS[@]}"} --python "$PY" --no-deps --index-url "https://pypi.johnsnowlabs.com/$S" \
      "spark-nlp-jsl==$JSL" 2>&1 | sed "s|$S|***|g"
  fi
fi

echo "== check"
"$PY" -m deidlake.doctor --port "${PORT:-8767}" || true
echo
echo "start: ./run.sh   (it uses .venv; PORT=8767 ./run.sh for another port)"
