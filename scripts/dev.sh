#!/usr/bin/env bash
# Local development: one command starts the API (ql web) and the frontend (Vite, reloads on code changes).
#
#   ./scripts/dev.sh                            # homepage http://localhost:5173/, dashboard /dashboard/, API on 8010
#   API_PORT=8011 WEB_PORT=5174 ./scripts/dev.sh
#
# Database: by default the member account on the production DB from .env.dev (read by quantlab/core/settings.py;
# .env overrides it). Pages work; write operations are refused.
# Ctrl-C stops both.
# If you only use the console and don't change the frontend, `uv run ql web` alone is enough (it serves the built pages).
set -euo pipefail

cd "$(dirname "$0")/.."
API_PORT="${API_PORT:-8010}"
WEB_PORT="${WEB_PORT:-5173}"

for port in "$API_PORT" "$WEB_PORT"; do
  if lsof -ti "tcp:$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use: stop the process using it, or pick another port (API_PORT / WEB_PORT)" >&2
    exit 1
  fi
done

echo "Database: settings from .env.dev / .env (by default the member account on the production DB)"

[[ -d web/node_modules ]] || pnpm --dir web install

uv run ql web --port "$API_PORT" &
api=$!
trap 'kill "$api" 2>/dev/null || true; wait "$api" 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM

# Wait for the API before starting the frontend; stop if the API doesn't come up
for _ in $(seq 60); do
  if ! kill -0 "$api" 2>/dev/null; then
    echo "The API did not start; see the error above" >&2
    exit 1
  fi
  curl -sf "http://127.0.0.1:$API_PORT/health" >/dev/null && break
  sleep 0.5
done

echo "Homepage: http://localhost:$WEB_PORT/    Dashboard: http://localhost:$WEB_PORT/dashboard/    API: http://localhost:$API_PORT"
QUANTLAB_API_PORT="$API_PORT" pnpm --dir web dev --port "$WEB_PORT" --strictPort
