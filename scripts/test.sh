#!/usr/bin/env bash
# Backend: unit + integration tests (integration uses a separate secforce_test database). Frontend: type check + vitest.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
(cd "$ROOT/backend" && .venv/bin/python -m pytest "$@")
(cd "$ROOT/frontend" && npx tsc -p tsconfig.json --noEmit && npx vitest run)
