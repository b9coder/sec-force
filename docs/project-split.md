# Splitting SecForce into three team projects (proposal)

Status: **proposal, nothing moved yet.** Branch `split/three-projects`.

## What the code looks like today

- `backend/` is one FastAPI app (`app.main`) with 13 routers, the agent runtime, the scheduler, Alembic migrations and seeding. It runs as one container (host port 8001).
- `frontend/` is one React/Vite app. `/chat`, `/intelligence`, `/investigations`, `/plans` and `/jobs` are the analyst UI; everything under `/admin` (Agent Intelligence Studio, governance, prompts admin, data explorer, settings) is the admin UI. Both share `components/`, `hooks/`, `lib/`, `services/api.ts` and `types/`.
- One Postgres database (`secforce`, schemas `public` + `secdata`), one migration chain.

The Python packages are tightly coupled. The agent runtime (`agents`) imports `studio`, `ontology`, `playbooks`, `analytics`, `data_access` and `sandbox`, and `studio` and `evaluation` import `agents` back (cycles). So `studio`, `ontology`, `evaluation` and `data_access` can't be pulled out of the agent module without a rewrite. They belong to the agent module, and the admin API is a thin HTTP layer over them.

## Proposed layout (one repo, three owned folders + shared)

```
secforce/
├─ shared/
│  ├─ db/                 python pkg `secforce_shared`: core (config, db, logging), models, schemas,
│  │                      settings_service, Alembic migrations, postgres init.sql, sample-data generator
│  └─ web/                npm pkg `@secforce/web`: ui/common/charts/insights/analysis/exploration/prompts
│                         components, hooks, lib, api client, types
├─ agent/                 TEAM 3 · python pkg `secforce_agent`
│                         agents, analytics, exploration, playbooks, sandbox, data_access, ontology,
│                         studio, evaluation, prompts (service), scheduler, email, domains/*.yaml,
│                         seed/load_domains + its tests
├─ chat/                  TEAM 1
│  ├─ api/                FastAPI `secforce_chat_api` → :8001
│  │                      chat, investigations, insights, plans, prompts (analyst), exports, dashboard,
│  │                      jobs + email, runs the scheduler
│  └─ web/                React app → :8080  (Chat, Intelligence, Investigations, Plans, Jobs)
├─ admin/                 TEAM 2
│  ├─ api/                FastAPI `secforce_admin_api` → :8002
│  │                      ontology, catalog/playbooks, studio, evaluation, explorer, settings,
│  │                      prompts admin, feedback summary
│  └─ web/                React app → :8081  (all /admin pages)
├─ docker-compose.yml     one stack, project `secforce`: postgres, migrate (one-shot), chat-api,
│                         admin-api, chat-web, admin-web, mailpit
└─ CODEOWNERS             chat/ → team 1, admin/ → team 2, agent/ → team 3, shared/ → all three
```

How the pieces connect:

- **Agent module is a Python library** installed into both API images (no behaviour change, no new network hop). Its public surface is what the APIs import today (`secforce_agent.agents.runner`, `.studio`, `.ontology` …).
- **One database, one migration chain** in `shared/db`. A one-shot `migrate` container runs `alembic upgrade head` + seeding before either API starts, so the two APIs never race on migrations.
- **Read endpoints both UIs need** (`/api/domains`, `/api/health`, `/api/settings` read, capability/ontology/playbook lists) are served by both APIs from shared routers, so each UI talks only to its own API.
- **Scheduler** runs only in chat-api (Jobs is a chat feature); admin-api starts with `SCHEDULER_ENABLED=false`.
- **Cross-links**: the chat UI's "Admin" link goes to `http://localhost:8081/admin`, and the admin UI's "Back to app" link goes to `:8080` (set by `VITE_CHAT_URL` / `VITE_ADMIN_URL`). Old `/admin/...` URLs on 8080 redirect to 8081.
- Ports 8000 and 5173 stay untouched. Tests are split per project; `scripts/test.sh` runs all of them.

## Decisions for nj

1. **Agent module as a library (recommended)** vs. its own HTTP service. A service gives harder team boundaries but means re-plumbing chat streaming (SSE) through a second hop; I'd do that later if needed.
2. **Admin UI on its own port 8081 (recommended)** vs. kept at `localhost:8080/admin` behind a gateway. Same-origin needs a path-based proxy because both UIs call overlapping `/api/...` paths.
3. **One repo with CODEOWNERS (recommended)** vs. three git repos. Shared migrations and the shared web package are much simpler in one repo; folders can be split into repos later with `git subtree split`.
