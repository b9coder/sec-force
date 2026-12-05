# Shared layer (all teams)

* `python/` — package `secforce_shared`: config, database, models, schemas, Alembic migrations (`python/migrations`,
  the only migration chain), data access (SQL validator, providers, read-only executor), ontology service, Studio
  registry and policies, settings, prompt service, sample-data generator, the metadata contract (`metadata.py`) and
  the agent client (`agent_client.py`). Its pytest plugin (`testing.py`) wires all three apps in-process for tests.
* `web/` — npm package `@secforce/web`, imported as `@shared/...`: design system, shared components, hooks, API
  client, types and cross-app links (`lib/apps.tsx`).
* `postgres/init.sql` — database roles. `sample_datasets/` — CSV export of the generated data.

Changes here affect every team and need review from all three (see `.github/CODEOWNERS`).

```bash
scripts/test.sh shared
npm test -w @secforce/web
```
