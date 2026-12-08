#!/usr/bin/env bash
# One-time local setup without Docker: database + roles, one Python env for all projects, migrations, sample data,
# domain packs, npm workspaces. Requires PostgreSQL 14+ running locally, Python 3.12+, Node 20+.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PGHOST="${PGHOST:-localhost}" PGUSER_ADMIN="${PGUSER_ADMIN:-postgres}"

echo "==> database and roles (as $PGUSER_ADMIN@$PGHOST)"
psql -h "$PGHOST" -U "$PGUSER_ADMIN" -v ON_ERROR_STOP=0 <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'secforce') THEN CREATE ROLE secforce LOGIN PASSWORD 'secforce' CREATEDB; END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'secforce_reader') THEN CREATE ROLE secforce_reader LOGIN PASSWORD 'secforce_reader'; END IF;
END $$;
SELECT 'CREATE DATABASE secforce OWNER secforce' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'secforce')\gexec
GRANT CONNECT ON DATABASE secforce TO secforce_reader;
SQL

[ -f "$ROOT/.env" ] || cp "$ROOT/.env.example" "$ROOT/.env"

echo "==> python environment ($ROOT/.venv): shared, agent, chat API, admin API"
cd "$ROOT"
REQS=(-r shared/python/requirements.txt -r agent/requirements.txt -r chat/api/requirements.txt -r admin/api/requirements.txt -r mcp-server/requirements.txt pytest)
if command -v uv >/dev/null; then
  uv venv -q .venv && uv pip install -q --python .venv/bin/python "${REQS[@]}"
  uv pip install -q --python .venv/bin/python --no-deps -e shared/python -e agent -e chat/api -e admin/api -e mcp-server
else
  python3 -m venv .venv && .venv/bin/pip install -q "${REQS[@]}"
  .venv/bin/pip install -q --no-deps -e shared/python -e agent -e chat/api -e admin/api -e mcp-server
fi

echo "==> migrations, sample data, domain packs"
(cd shared/python && "$ROOT/.venv/bin/alembic" upgrade head)
"$ROOT/scripts/seed.sh"

echo "==> frontend dependencies (npm workspaces)"
npm install --silent

echo "Done. Start everything with scripts/run-dev.sh"
