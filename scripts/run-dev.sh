#!/usr/bin/env bash
# Run the three Python services and both Vite dev servers locally, with reload:
#   chat API :8001 (with scheduler)   admin API :8002   agent :8003   MCP server :8004   chat UI :5180   admin UI :5181/admin
# Ports 8000 and 5173 are left free on purpose (another project uses them).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UV="$ROOT/.venv/bin/uvicorn"
set -a; [ -f "$ROOT/.env" ] && . "$ROOT/.env"; set +a
export AGENT_API_URL="${AGENT_API_URL:-http://localhost:8003}" ADMIN_API_URL="${ADMIN_API_URL:-http://localhost:8002}"
export CHAT_API_URL="${CHAT_API_URL:-http://localhost:8001}" DATA_SERVICE_URL="${DATA_SERVICE_URL:-http://localhost:8004}" INTERNAL_API_TOKEN="${INTERNAL_API_TOKEN:-secforce-local-internal-token}"

PIDS=()
trap 'kill "${PIDS[@]}" 2>/dev/null' EXIT
(cd "$ROOT/admin/api" && "$UV" admin_api.main:app --reload --reload-dir admin_api --reload-dir ../../shared/python/secforce_shared --port 8002) & PIDS+=($!)
(cd "$ROOT/agent" && "$UV" secforce_agent.service:app --reload --reload-dir secforce_agent --reload-dir ../shared/python/secforce_shared --port 8003) & PIDS+=($!)
(cd "$ROOT/mcp-server" && MCP_API_TOKEN="${MCP_API_TOKEN:-secforce-local-mcp-token}" "$UV" secforce_mcp.server:app --reload --reload-dir secforce_mcp --reload-dir ../shared/python/secforce_shared --port 8004) & PIDS+=($!)
(cd "$ROOT/chat/api" && "$UV" chat_api.main:app --reload --reload-dir chat_api --reload-dir ../../shared/python/secforce_shared --port 8001) & PIDS+=($!)
(cd "$ROOT" && npm run dev:admin) & PIDS+=($!)
cd "$ROOT" && npm run dev:chat
