# Agent project (Team 3)

The LangGraph agent as an internal HTTP service: understanding, ontology resolution, capability selection,
planning, playbook execution, analytics, scoring, narratives and the Python sandbox.

| | Path | Runs on |
|---|---|---|
| Service (FastAPI) | `agent/secforce_agent/service.py` | http://localhost:8003/docs (needs `X-Internal-Token`) |

**API:** `/v1/investigations` (SSE), `/v1/investigations/{id}/resume`, `/v1/plans`, `/v1/capabilities/run`,
`/v1/glossary/resolve`, `/v1/sandbox/validate`, `/v1/domain-scope/expansion`, `/v1/meta`, `/v1/llm`
(see docs/api-reference.md). Callers use `secforce_shared.agent_client`.

**Metadata comes from the admin API**, never from the database: use `meta(db)` (`secforce_agent/metadata.py`) or
the shared readers (registry, settings, ontology service), which follow the session's `metadata_source`. Selecting
a metadata table through the agent's session raises. The agent writes its own run data (investigations, plans,
insights, query audit) and reads `secdata` through the read-only executor.

LLM keys (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) are read only by this service.

```bash
scripts/test.sh agent
```
