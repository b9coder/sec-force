#!/usr/bin/env bash
# One-time local setup without Docker: database + roles, Python env, migrations, sample data, domain packs, npm deps.
# Requires: PostgreSQL 14+ running locally, Python 3.12+, Node 20+. Uses `uv` if present, else venv + pip.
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

echo "==> python environment"
cd "$ROOT/backend"
if command -v uv >/dev/null; then uv venv -q .venv && uv pip install -q --python .venv/bin/python -r requirements.txt
else python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; fi

echo "==> migrations, sample data, domain packs"
.venv/bin/alembic upgrade head
"$ROOT/scripts/seed.sh"

echo "==> frontend dependencies"
cd "$ROOT/frontend" && npm install --silent

echo "Done. Start everything with scripts/run-dev.sh"
