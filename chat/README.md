# Chat project (Team 1)

The analyst workspace and its API.

| | Path | Runs on |
|---|---|---|
| Web app (React) | `chat/web` | http://localhost:8080 (docker), :5180 (`npm run dev:chat`) |
| API (FastAPI) | `chat/api/chat_api` | http://localhost:8001/docs |

**Owns:** chat and its SSE stream, conversations, investigations and insights, analysis plan approval, the Prompt
Library (browse, favourite, execute), Security Intelligence dashboard, CSV exports, scheduled jobs, the scheduler
and email reports.

**Depends on:** the agent service for every analysis (`secforce_shared.agent_client`: start/resume investigations,
plans, domain expansion), `shared/python` for models and settings, `shared/web` for components and the API client.
The admin portal is linked from the sidebar and lives on :8081.

```bash
scripts/test.sh chat                      # API tests
npm run typecheck -w @secforce/chat-web && npm test -w @secforce/chat-web
```
