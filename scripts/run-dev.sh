#!/usr/bin/env bash
# Run the API (with scheduler) on :8000 and the Vite dev server on :5173.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend" && .venv/bin/uvicorn app.main:app --reload --reload-dir app --port 8000 &
API=$!
trap 'kill $API 2>/dev/null' EXIT
cd "$ROOT/frontend" && npx vite --port 5173
