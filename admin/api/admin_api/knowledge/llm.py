"""The Knowledge Manager's own language-model client (separate from the Data Analysis Agent's).

Used for: decomposing intent, extracting structured criteria from an SME's wording, judging conceptual duplication
and contradictions (advisory only), and writing the conversational reply. Every use has a deterministic fallback, so
the workspace works without API keys and every critical decision stays rule-based. Provider and model come from
Settings > LLM and the environment, exactly like the analytical agent; keys are read from the environment only.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, Field

from secforce_shared.core.config import get_settings

log = logging.getLogger("secforce.knowledge.llm")

DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-4.1", "openrouter": "~anthropic/claude-sonnet-latest", "mock": "km-deterministic-1"}

SYSTEM = (
    "You are the Security Knowledge Manager, an information security architect who helps SMEs maintain the knowledge that a separate "
    "Data Analysis Agent uses: security context, ontology, metrics, analytical capabilities, playbooks, data access and agent policies. "
    "You never invent enterprise policy and never present an assumption as an approved definition: label every statement as the user's, "
    "an existing approved definition (cite its key), or your recommendation. You do not analyse production data."
)


def _key_for(provider: str) -> str | None:
    s = get_settings()
    return {"anthropic": s.anthropic_api_key, "openai": s.openai_api_key, "openrouter": s.openrouter_api_key}.get(provider)


def resolve_provider(cfg: dict[str, Any] | None) -> tuple[str, str]:
    s = get_settings()
    cfg = cfg or {}
    provider = (cfg.get("provider") or s.llm_provider or "auto").lower()
    if provider == "auto":
        provider = next((p for p in ("anthropic", "openai", "openrouter") if _key_for(p)), "mock")
    if provider not in DEFAULT_MODELS or (provider != "mock" and not _key_for(provider)):
        provider = "mock"
    model = DEFAULT_MODELS["mock"] if provider == "mock" else (cfg.get("model") or s.llm_model or
                                                               (s.openrouter_model if provider == "openrouter" else None) or DEFAULT_MODELS[provider])
    return provider, model


class IntentOut(BaseModel):
    operation: str = Field(description="create | update | improve | review | consistency | duplicates | explain")
    components: list[str] = Field(default_factory=list, description="component keys involved, most important first")
    subject: str = Field(default="", description="the concept the user is defining or changing, e.g. 'Critical Application'")
    reasoning: str = ""


class CriteriaOut(BaseModel):
    match: str = Field(default="any", description="'all' when every criterion is mandatory, 'any' when they are alternatives")
    rules: list[dict[str, Any]] = Field(default_factory=list, description="[{entity?, attribute, operator, value?}] using only listed attributes")
    unmapped: list[str] = Field(default_factory=list, description="criteria the listed attributes cannot express")


class SemanticJudgement(BaseModel):
    judgements: list[dict[str, Any]] = Field(default_factory=list,
                                             description="[{kind, key, relation: duplicate|overlap|conflict|distinct, explanation}]")


class KnowledgeLLM:
    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        self.provider, self.model = resolve_provider(cfg)
        self._chat = None
        self.calls = 0

    @property
    def is_live(self) -> bool:
        return self.provider != "mock"

    def describe(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "live": self.is_live}

    def chat(self):
        if self._chat is None:
            s = get_settings()
            if self.provider == "anthropic":
                from langchain_anthropic import ChatAnthropic

                self._chat = ChatAnthropic(model=self.model, api_key=s.anthropic_api_key, temperature=0.1, max_tokens=2048, timeout=60)
            elif self.provider in ("openai", "openrouter"):
                from langchain_openai import ChatOpenAI

                kw = {"base_url": s.openrouter_base_url, "default_headers": {"X-Title": "SecForce Knowledge Manager"}} if self.provider == "openrouter" else {}
                self._chat = ChatOpenAI(model=self.model, api_key=_key_for(self.provider), temperature=0.1, timeout=90, **kw)
            else:
                raise RuntimeError("the deterministic provider has no chat model")
        return self._chat

    def _structured(self, schema: type[BaseModel], user: str) -> BaseModel:
        self.calls += 1
        kw = {"method": "function_calling"} if self.provider == "openrouter" else {}
        return self.chat().with_structured_output(schema, **kw).invoke([("system", SYSTEM), ("user", user)])

    # ------------------------------------------------------------------ tasks (each returns None to fall back)
    def intent(self, message: str, components: list[dict[str, Any]]) -> IntentOut | None:
        if not self.is_live:
            return None
        try:
            comps = "\n".join(f"- {c['key']}: {c['label']} ({c['help']})" for c in components)
            return self._structured(IntentOut, f"Components:\n{comps}\n\nSME request: {message}\n\nDecompose the request.")
        except Exception as e:
            log.warning("intent decomposition fell back to rules (%s)", type(e).__name__)
            return None

    def criteria(self, text: str, entity: str, attributes: list[dict[str, Any]], related: dict[str, list[dict[str, Any]]]) -> CriteriaOut | None:
        if not self.is_live:
            return None
        try:
            attrs = "\n".join(f"- {entity}.{a['name']} ({a['type']}): {a['description']}" for a in attributes)
            rel = "\n".join(f"- {e}.{a['name']} ({a['type']}): {a['description']}" for e, xs in related.items() for a in xs)
            return self._structured(CriteriaOut, f"Entity: {entity}\nAttributes:\n{attrs}\nRelated entity attributes (use 'entity'):\n{rel}\n\n"
                                                 f"Criteria stated by the SME: {text}\n\nOperators: eq, neq, in, not_in, gt, gte, lt, lte, is_true, is_false. "
                                                 "Express only what the SME stated; put anything the attributes cannot express in 'unmapped'.")
        except Exception as e:
            log.warning("criteria extraction fell back to rules (%s)", type(e).__name__)
            return None

    def semantic_review(self, proposal: Any, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not self.is_live:
            return []
        c = "\n".join(f"- {x['kind']}:{x['key']} '{x['name']}': {x.get('description', '')[:300]}" for x in candidates)
        out = self._structured(SemanticJudgement, f"Proposed {proposal.kind} '{proposal.name}': {proposal.text()[:800]}\n\nExisting records:\n{c}\n\n"
                                                  "For each existing record, is it a duplicate, an overlap, a conflict (same concept, contradictory "
                                                  "meaning) or distinct? Explain in one sentence, citing the record.")
        return list(out.judgements)

    def reply(self, brief: dict[str, Any], fallback: str) -> str:
        """Phrase the reply from a structured brief. Facts come only from the brief; on any failure the template is used."""
        if not self.is_live:
            return fallback
        try:
            self.calls += 1
            msg = self.chat().invoke([("system", SYSTEM + " Write a concise reply (under 180 words) in plain sentences. Use only facts in the brief. "
                                                          "Name records by name and key. End with the questions or next step from the brief."),
                                      ("user", json.dumps(brief, default=str)[:12000])])
            text = msg.content if isinstance(msg.content, str) else "".join(b.get("text", "") for b in msg.content if isinstance(b, dict))
            return text.strip() or fallback
        except Exception as e:
            log.warning("reply generation fell back to template (%s)", type(e).__name__)
            return fallback
