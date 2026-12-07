#!/usr/bin/env bash
# One command for the demo: ./run.sh                 (uses .env if present: OpenAI key, Neo4j)
#                             ./run.sh --offline       (ignores keys and Neo4j: keyword extraction + CSV graph)
#                             ./run.sh --demo-weather  (WEATHER_DEMO=1: one ILLUSTRATIVE storm alert at Polyvest, Antwerp)
#                             NEWS_LIVE=1 ./run.sh     (adds live Google News RSS headlines to the risk feed)
# Flags combine, e.g. ./run.sh --offline --demo-weather
# Creates/uses .venv, installs requirements, starts the API (:8000) and the dashboard (:8501). Ctrl-C stops both.
set -euo pipefail
cd "$(dirname "$0")"

API_PORT="${API_PORT:-8000}"
UI_PORT="${UI_PORT:-8501}"
OFFLINE=0
for arg in "$@"; do
  case "$arg" in
    --offline) OFFLINE=1 ;;
    --demo-weather) export WEATHER_DEMO=1 ;;
    *) echo "Unknown option $arg (use --offline, --demo-weather)"; exit 1 ;;
  esac
done

# Python >= 3.11
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for c in python3.14 python3.13 python3.12 python3.11 python3; do
    if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$c"; break; fi
  done
fi
[ -n "$PY" ] || { echo "Python 3.11+ not found (macOS: brew install python@3.12)"; exit 1; }

# .venv + requirements (reinstalled only when requirements.txt changes)
if [ ! -x .venv/bin/python ]; then
  echo "Creating .venv with $PY"
  "$PY" -m venv .venv
fi
STAMP=.venv/.requirements.sha
SUM="$(shasum requirements.txt | cut -d' ' -f1)"
if [ "$(cat "$STAMP" 2>/dev/null)" != "$SUM" ]; then
  echo "Installing requirements"
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  echo "$SUM" > "$STAMP"
fi

# secrets: only from .env, never printed
if [ "$OFFLINE" = 1 ]; then
  unset OPENAI_API_KEY NEO4J_URI NEO4J_USER NEO4J_USERNAME NEO4J_PASSWORD NEWS_LIVE
  echo "Offline mode: keyword extraction, CSV graph, no live news"
elif [ -f .env ]; then
  set -a; . ./.env; set +a
fi
[ "${WEATHER_DEMO:-}" = 1 ] && echo "Demo weather: one ILLUSTRATIVE storm alert at Polyvest (Antwerp), labelled as such"

for p in "$API_PORT" "$UI_PORT"; do
  if lsof -nP -iTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $p is in use. Stop that process or run: API_PORT=8010 UI_PORT=8511 ./run.sh"; exit 1
  fi
done

mkdir -p .venv/logs
PIDS=""
cleanup() { [ -n "$PIDS" ] && kill $PIDS 2>/dev/null; wait 2>/dev/null; echo; echo "Stopped."; }
trap cleanup EXIT
trap 'exit 130' INT TERM

.venv/bin/uvicorn backend.api:app --port "$API_PORT" > .venv/logs/api.log 2>&1 &
PIDS="$!"
API_URL="http://localhost:$API_PORT" .venv/bin/streamlit run app/app.py --server.port "$UI_PORT" --server.headless true \
  --browser.gatherUsageStats false --runner.magicEnabled false --client.toolbarMode minimal > .venv/logs/dashboard.log 2>&1 &
PIDS="$PIDS $!"

printf "Starting"
for _ in $(seq 1 60); do
  if curl -fs "http://localhost:$API_PORT/health" >/dev/null && curl -fs "http://localhost:$UI_PORT/_stcore/health" >/dev/null; then
    echo
    echo "Dashboard: http://localhost:$UI_PORT"
    echo "API:       http://localhost:$API_PORT/docs   (logs in .venv/logs/, Ctrl-C to stop)"
    [ "$(uname)" = "Darwin" ] && [ -z "${NO_BROWSER:-}" ] && open "http://localhost:$UI_PORT"
    while kill -0 $PIDS 2>/dev/null; do sleep 1; done  # until one of them exits
    echo "A server stopped; see .venv/logs/api.log and .venv/logs/dashboard.log"; exit 1
  fi
  printf "."; sleep 1
done
echo; echo "Did not start within 60 s; see .venv/logs/api.log and .venv/logs/dashboard.log"; exit 1
