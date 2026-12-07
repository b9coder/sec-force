#!/usr/bin/env sh
# One-shot database bootstrap, run before any API starts (docker compose service `bootstrap`):
# apply the shared migrations, generate the deterministic sample data on first start, load the domain packs.
set -e

echo "[bootstrap] applying migrations"
cd /app/db && alembic upgrade head

SEEDED=$(python - <<'PY'
from sqlalchemy import create_engine, text
from secforce_shared.core.config import get_settings
e = create_engine(get_settings().database_url)
with e.connect() as c:
    print("yes" if c.execute(text("SELECT to_regclass('secdata.dataset_meta') IS NOT NULL")).scalar() else "no")
PY
)
if [ "$SEEDED" = "no" ] || [ "${SEED_ON_START:-auto}" = "always" ]; then
  echo "[bootstrap] generating deterministic sample datasets"
  python -m secforce_shared.seed.generate_sample_data --seed "${SEED:-42}" ${SEED_AS_OF:+--as-of "$SEED_AS_OF"}
fi

echo "[bootstrap] loading threat intelligence (CISA KEV, FIRST EPSS; snapshot when offline)"
python -m secforce_shared.threat_intel.ingest || echo "[bootstrap] threat intelligence not loaded; signals run without KEV/EPSS enrichment"

echo "[bootstrap] loading ontology, capabilities, playbooks, Studio registries and prompts"
python -m admin_api.seed.load_domains
echo "[bootstrap] done"
