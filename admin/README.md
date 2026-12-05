# Admin project (Team 2)

The admin portal and its API: everything that defines what the agent knows, can run and how it is configured.

| | Path | Runs on |
|---|---|---|
| Web app (React) | `admin/web` | http://localhost:8081/admin (docker), :5181/admin (`npm run dev:admin`) |
| API (FastAPI) | `admin/api/admin_api` | http://localhost:8002/docs |

**Owns:** ontology, analytical catalog, playbooks, the Agent Intelligence Studio (security context, glossary, metrics, queries, data
sources, policies, output schemas, governance), evaluation, prompt management, data explorer, settings, the domain
packs (`admin_api/domains/*/`) and their loader, and the database bootstrap (`scripts/bootstrap.sh`).

**Hosts the Security Knowledge Manager** (`admin_api/knowledge/`, `/api/knowledge-manager`, page *AI Knowledge Manager*):
a separate LangGraph agent that plans, validates and drafts knowledge changes across all seven components for human
approval. It never imports `secforce_agent` and never publishes on its own. See [docs/knowledge-manager.md](../docs/knowledge-manager.md).

**Serves the agent** every admin-managed definition through the metadata API
(`admin_api/routers/metadata.py`, `GET /internal/metadata/v1/...`). When you add a metadata table or column the
agent needs, add it to `secforce_shared/metadata.py` and this router.

**Depends on:** the agent service to test capabilities, metrics, playbooks and glossary terms and to run evaluation
cases; the chat API for scheduler status.

```bash
scripts/test.sh e2e                       # the admin API is covered by the cross-project tests
npm run typecheck -w @secforce/admin-web && npm test -w @secforce/admin-web
```
