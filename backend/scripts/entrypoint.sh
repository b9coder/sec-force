#!/usr/bin/env sh
# Container entrypoint: migrate, seed sample data on first start, load domain packs, then serve.
set -e
cd /app

echo "[entrypoint] applying migrations"
alembic upgrade head

SEEDED=$(python - <<'PY'
from sqlalchemy import create_engine, text
from app.core.config import get_settings
e = create_engine(get_settings().database_url)
with e.connect() as c:
    print("yes" if c.execute(text("SELECT to_regclass('secdata.dataset_meta') IS NOT NULL")).scalar() else "no")
PY
)
if [ "$SEEDED" = "no" ] || [ "${SEED_ON_START:-auto}" = "always" ]; then
  echo "[entrypoint] generating deterministic sample datasets"
  python -m app.seed.generate_sample_data --seed "${SEED:-42}" ${SEED_AS_OF:+--as-of "$SEED_AS_OF"}
fi

echo "[entrypoint] loading ontology, capabilities and playbooks"
python -m app.seed.load_domains

exec uvicorn app.main:app --host 0.0.0.0 --port 8000 ${UVICORN_EXTRA_ARGS}
