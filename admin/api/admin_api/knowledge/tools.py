"""The Security Knowledge Manager's dedicated tools, and its permission boundary.

Each tool declares a scope. The agent's own grant (`AGENT_SCOPES`) lets it read, validate, author drafts and submit them
for approval on the user's behalf; it can never approve, publish or roll back: those scopes are only exercised by a
human through the API (`human=True`), and the backend still checks the human's role (`Actor`) for every call. The agent
has no tool that runs analytical queries against production data; that belongs to the Data Analysis Agent.

Every call is traced (tool, arguments, short result) into the turn's trace and audited when it changes anything.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy.orm import Session

from admin_api.knowledge import changes, review as review_mod
from admin_api.knowledge.components import STAGED_KINDS, draft_kind, live_kind
from admin_api.knowledge.index import KnowledgeIndex
from admin_api.knowledge.validation import Proposal, Validator, summarize
from secforce_shared.studio import registry
from secforce_shared.studio.identity import Actor

AGENT_SCOPES = frozenset({"read", "validate", "author", "submit"})
HUMAN_ONLY = frozenset({"approve", "publish", "rollback"})


class ToolDenied(PermissionError):
    pass


@dataclass
class ToolContext:
    db: Session
    actor: Actor
    llm: Any = None
    scopes: frozenset[str] = AGENT_SCOPES
    human: bool = False  # True only for calls a person triggered through the API (buttons), never for the graph
    trace: list[dict[str, Any]] = field(default_factory=list)
    _idx: KnowledgeIndex | None = None

    @property
    def index(self) -> KnowledgeIndex:
        if self._idx is None:
            self._idx = KnowledgeIndex(self.db)
        return self._idx

    def refresh(self) -> None:
        self._idx = None

    def call(self, name: str, **kwargs: Any) -> Any:
        tool = TOOLS.get(name)
        if tool is None:
            raise KeyError(f"unknown tool '{name}'")
        if tool.scope in HUMAN_ONLY and not self.human:
            self.trace.append({"tool": name, "denied": True, "reason": "human-only action"})
            raise ToolDenied(f"'{name}' needs a person to confirm it in the workspace; the agent cannot do it")
        if tool.scope not in self.scopes and tool.scope not in HUMAN_ONLY:
            raise ToolDenied(f"the Knowledge Manager is not granted '{tool.scope}'")
        t0 = time.perf_counter()
        out = tool.fn(self, **kwargs)
        self.trace.append({"tool": name, "scope": tool.scope, "args": _brief(kwargs), "result": _brief_result(out),
                           "ms": int((time.perf_counter() - t0) * 1000)})
        if tool.scope not in ("read", "validate"):
            self.refresh()
        return out


@dataclass
class Tool:
    name: str
    scope: str
    description: str
    fn: Callable[..., Any]


TOOLS: dict[str, Tool] = {}


def tool(name: str, scope: str, description: str):
    def deco(fn):
        TOOLS[name] = Tool(name, scope, description, fn)
        return fn
    return deco


def _brief(kwargs: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in kwargs.items():
        if k in ("proposal", "proposals", "intent"):
            out[k] = getattr(v, "key", None) or (len(v) if isinstance(v, list) else str(v)[:80])
        elif isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v if not isinstance(v, str) else v[:120]
        elif isinstance(v, list):
            out[k] = f"[{len(v)}]"
    return out


def _brief_result(out: Any) -> Any:
    if isinstance(out, list):
        return f"{len(out)} result(s)"
    if isinstance(out, dict):
        for k in ("ok", "status", "total"):
            if k in out:
                return {k: out[k]}
        return f"{len(out)} field(s)"
    return str(out)[:80] if out is not None else None


# ----------------------------------------------------------------------------- read
@tool("search_knowledge_registry", "read", "Search all seven components by name, description, domain, entity and meaning.")
def search_knowledge_registry(ctx: ToolContext, query: str, kinds: list[str] | None = None, components: list[str] | None = None,
                              domain: str | None = None, entity: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    return ctx.index.search(query, kinds=kinds, components=components, domain=domain, entity=entity, limit=limit)


@tool("get_knowledge_record", "read", "Full record (latest version, published version and spec) of one knowledge item.")
def get_knowledge_record(ctx: ToolContext, kind: str, key: str) -> dict[str, Any] | None:
    r = ctx.index.find(kind, key)
    return r.summary(with_spec=True) if r else None


@tool("get_record_dependencies", "read", "What a record uses and what uses it, with each reference's lifecycle state.")
def get_record_dependencies(ctx: ToolContext, kind: str, key: str) -> dict[str, Any]:
    return ctx.index.dependencies(kind, key)


@tool("analyze_semantic_duplicates", "read", "Duplicate and conflict analysis of a proposed or existing record against the registry.")
def analyze_semantic_duplicates(ctx: ToolContext, proposal: Proposal | None = None, kind: str | None = None, key: str | None = None) -> list[dict[str, Any]]:
    if proposal is None:
        r = ctx.index.find(kind or "", key or "")
        if r is None:
            return []
        proposal = Proposal(kind=r.kind, key=r.key, action="update", name=r.name, domain=r.domain, description=r.description, spec=r.spec)
    v = Validator(ctx.db, ctx.index, siblings=[proposal], actor=ctx.actor, llm=ctx.llm)
    return [f for f in v._duplicates(proposal) + v._conflicts(proposal) + (v._llm_semantic(proposal) if ctx.llm is not None else [])]


@tool("retrieve_version_history", "read", "Every version of a record, with status, author and approver, plus its audit trail.")
def retrieve_version_history(ctx: ToolContext, kind: str, key: str) -> dict[str, Any]:
    from sqlalchemy import select

    from secforce_shared.models import StudioAudit

    dk = draft_kind(kind)
    audit = [{"at": a.at.isoformat(), "actor": a.actor, "role": a.role, "action": a.action, "version": a.version, "details": a.details or {}}
             for a in ctx.db.scalars(select(StudioAudit).where(StudioAudit.kind.in_((dk, live_kind(kind))), StudioAudit.key == key)
                                     .order_by(StudioAudit.id.desc()).limit(100))]
    return {"kind": kind, "key": key, "versions": ctx.index.version_history(kind, key), "audit": audit}


@tool("review_knowledge_health", "read", "Read-only health review of a domain's knowledge with a prioritised remediation plan.")
def review_knowledge_health(ctx: ToolContext, domain: str | None = None, focus: str | None = None) -> dict[str, Any]:
    return review_mod.review(ctx.index, domain, focus=focus)


# ----------------------------------------------------------------------------- validate
def _validate_one(ctx: ToolContext, proposal: Proposal, siblings: list[Proposal] | None = None) -> dict[str, Any]:
    f = Validator(ctx.db, ctx.index, siblings=siblings or [proposal], actor=ctx.actor, llm=ctx.llm).validate(proposal)
    return {"ok": summarize(f)["ok"], "findings": f, "summary": summarize(f)}


for _name, _kinds in (("validate_security_context", ("security_context",)), ("validate_ontology", ("ontology_entity", "ontology_attribute", "ontology_relationship", "glossary_term")),
                      ("validate_metric", ("metric",)), ("validate_analytical_capability", ("capability", "capability_revision")),
                      ("validate_playbook", ("playbook", "playbook_revision")), ("validate_data_access", ("query_template", "data_source")),
                      ("validate_agent_policy", ("policy", "output_schema"))):
    def _make(kinds_: tuple[str, ...], name_: str):
        def fn(ctx: ToolContext, proposal: Proposal, siblings: list[Proposal] | None = None) -> dict[str, Any]:
            if proposal.kind not in kinds_:
                raise ValueError(f"{name_} validates {', '.join(kinds_)}, not {proposal.kind}")
            return _validate_one(ctx, proposal, siblings)
        return fn
    tool(_name, "validate", f"Deterministic validation (duplicates, conflicts, dependencies, schema, lifecycle) for {', '.join(_kinds)}.")(_make(_kinds, _name))

VALIDATOR_FOR = {"security_context": "validate_security_context", "ontology_entity": "validate_ontology", "ontology_attribute": "validate_ontology",
                 "ontology_relationship": "validate_ontology", "glossary_term": "validate_ontology", "metric": "validate_metric",
                 "capability": "validate_analytical_capability", "capability_revision": "validate_analytical_capability", "playbook": "validate_playbook",
                 "playbook_revision": "validate_playbook", "query_template": "validate_data_access", "data_source": "validate_data_access",
                 "policy": "validate_agent_policy", "output_schema": "validate_agent_policy"}


@tool("validate_change_set", "validate", "Validate every item of a change set against the registry and against each other.")
def validate_change_set(ctx: ToolContext, change_set_id: str) -> dict[str, Any]:
    cs = changes.get(ctx.db, change_set_id)
    return changes.validate(ctx.db, cs, ctx.actor, llm=ctx.llm)


# ----------------------------------------------------------------------------- author
@tool("generate_knowledge_record", "author", "Generate structured proposals (no writes) for an intent, grounded in existing records.")
def generate_knowledge_record(ctx: ToolContext, intent: Any, facts: dict[str, Any]) -> dict[str, Any]:
    from admin_api.knowledge.authoring import generate_knowledge_record as gen

    return gen(ctx.db, ctx.index, intent, facts, ctx.actor, ctx.llm)


@tool("create_change_set", "author", "Persist a dependency-aware change plan (nothing is drafted or published yet).")
def create_change_set(ctx: ToolContext, title: str, objective: str, domain: str | None, items: list[dict[str, Any]], session_id: str | None = None) -> dict[str, Any]:
    if not ctx.actor.can_author():
        raise ToolDenied(f"role '{ctx.actor.role}' cannot propose changes")
    cs = changes.create(ctx.db, title=title, objective=objective, domain=domain, items=items, who=ctx.actor, session_id=session_id)
    return {"id": cs.id, "status": cs.status}


@tool("create_draft_record", "author", "Write the change set's records as registry drafts (agents never use drafts) and validate them.")
def create_draft_record(ctx: ToolContext, change_set_id: str) -> dict[str, Any]:
    cs = changes.get(ctx.db, change_set_id)
    return changes.draft(ctx.db, cs, ctx.actor, llm=ctx.llm)


@tool("update_draft_record", "author", "Edit one proposed or drafted record, then re-validate the change set.")
def update_draft_record(ctx: ToolContext, change_set_id: str, item_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    cs = changes.get(ctx.db, change_set_id)
    return changes.update_item(ctx.db, cs, item_id, patch, ctx.actor, llm=ctx.llm)


# ----------------------------------------------------------------------------- submit / approve / publish
@tool("submit_for_approval", "submit", "Submit a validated change set for approval (every item goes to review together).")
def submit_for_approval(ctx: ToolContext, change_set_id: str) -> dict[str, Any]:
    cs = changes.get(ctx.db, change_set_id)
    changes.submit(ctx.db, cs, ctx.actor, llm=ctx.llm)
    return {"id": cs.id, "status": cs.status}


@tool("approve_change_set", "approve", "Approve a submitted change set (approver role; four-eyes when configured). Human only.")
def approve_change_set(ctx: ToolContext, change_set_id: str, note: str = "") -> dict[str, Any]:
    cs = changes.get(ctx.db, change_set_id)
    changes.approve(ctx.db, cs, ctx.actor, note=note)
    return {"id": cs.id, "status": cs.status}


@tool("publish_approved_change", "publish", "Publish an approved change set in dependency order, reporting partial failures. Human only.")
def publish_approved_change(ctx: ToolContext, change_set_id: str) -> dict[str, Any]:
    cs = changes.get(ctx.db, change_set_id)
    return changes.publish(ctx.db, cs, ctx.actor)


@tool("restore_version", "rollback", "Re-publish an earlier version of a record (rollback). Human only.")
def restore_version(ctx: ToolContext, kind: str, key: str, version: int) -> dict[str, Any]:
    return changes.restore_version(ctx.db, kind, key, version, ctx.actor)


def catalogue() -> list[dict[str, Any]]:
    return [{"name": t.name, "scope": t.scope, "description": t.description, "agent_may_call": t.scope in AGENT_SCOPES,
             "human_only": t.scope in HUMAN_ONLY} for t in TOOLS.values()]


def proposals_from(items: list[dict[str, Any]]) -> list[Proposal]:
    out = []
    for it in items:
        p = it.get("proposed") or {}
        out.append(Proposal(kind=it["target_kind"], key=it["target_key"], action=it.get("action", "create"), name=p.get("name") or it.get("title", ""),
                            domain=p.get("domain"), description=p.get("description") or "", spec=p.get("spec") or {}, base_version=it.get("base_version")))
    return out


__all__ = ["AGENT_SCOPES", "HUMAN_ONLY", "TOOLS", "ToolContext", "ToolDenied", "VALIDATOR_FOR", "catalogue", "proposals_from", "STAGED_KINDS", "registry"]
