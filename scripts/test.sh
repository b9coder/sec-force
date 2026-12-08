#!/usr/bin/env bash
# Every project's tests. Python integration tests use a separate secforce_test database.
#   scripts/test.sh              # all
#   scripts/test.sh agent        # one of: shared agent mcp chat e2e web (admin API is covered by e2e)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
WHICH="${1:-all}"
run() { [ "$WHICH" = all ] || [ "$WHICH" = "$1" ]; }
run shared && (echo "==> shared"; cd "$ROOT/shared/python" && $PY -m pytest tests)
run agent  && (echo "==> agent";  cd "$ROOT/agent" && $PY -m pytest)
run mcp    && (echo "==> MCP server"; cd "$ROOT/mcp-server" && $PY -m pytest)
run chat   && (echo "==> chat API"; cd "$ROOT/chat/api" && $PY -m pytest)
run e2e    && (echo "==> cross-project API tests"; cd "$ROOT/tests" && $PY -m pytest)
run web    && (echo "==> web: type check + vitest"; cd "$ROOT" && npm run typecheck && npm test)
echo "all green"
