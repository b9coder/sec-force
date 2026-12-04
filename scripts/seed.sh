#!/usr/bin/env bash
# Regenerate the deterministic sample datasets and (re)load ontology, capabilities and playbooks.
#   scripts/seed.sh                 # seed 42, anchored to today
#   SEED_AS_OF=2026-12-03 scripts/seed.sh
#   FORCE=1 scripts/seed.sh         # also overwrite entities/capabilities/playbooks edited in the UI
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
PY=.venv/bin/python
$PY -m app.seed.generate_sample_data --seed "${SEED:-42}" ${SEED_AS_OF:+--as-of "$SEED_AS_OF"} --csv-dir "$ROOT/data/sample_datasets"
$PY -m app.seed.load_domains ${FORCE:+--force}
