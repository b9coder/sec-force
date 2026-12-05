#!/usr/bin/env bash
# Regenerate the deterministic sample datasets and (re)load ontology, capabilities, playbooks and Studio registries.
#   scripts/seed.sh                 # seed 42, anchored to today
#   SEED_AS_OF=2026-12-03 scripts/seed.sh
#   FORCE=1 scripts/seed.sh         # also overwrite entities/capabilities/playbooks edited in the admin UI
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
cd "$ROOT"
$PY -m secforce_shared.seed.generate_sample_data --seed "${SEED:-42}" ${SEED_AS_OF:+--as-of "$SEED_AS_OF"} --csv-dir "$ROOT/shared/sample_datasets"
$PY -m admin_api.seed.load_domains ${FORCE:+--force}
