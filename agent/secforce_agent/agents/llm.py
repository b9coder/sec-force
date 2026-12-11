"""LLM abstraction: Anthropic Claude, OpenAI or OpenRouter through LangChain, with a deterministic mock.

The mock provider makes the whole platform usable without API keys: it classifies questions
with ontology/catalog keyword matching and writes template narratives. Live providers use
structured outputs (Pydantic) for classification and SQL generation.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from secforce_agent.agents.prompts import templates as P
from secforce_shared.core.config import get_settings

log = logging.getLogger(__name__)

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4.1",
    # OpenRouter ids are "<vendor>/<model>"; the "~" alias always points at the newest Claude Sonnet.
    "openrouter": "~anthropic/claude-sonnet-latest",
    "mock": "secforce-mock-1",
}
PROVIDERS = ["auto", "anthropic", "openai", "openrouter", "mock"]


def _key_for(provider: str) -> str | None:
    s = get_settings()
    return {"anthropic": s.anthropic_api_key, "openai": s.openai_api_key, "openrouter": s.openrouter_api_key}.get(provider)


CONFIDENCE = ("high", "medium", "low")
FITS = ("fits", "partial", "none")


class CapabilityPick(BaseModel):
    id: str = Field(description="A capability id from the catalog")
    confidence: str = Field(description="'high': its purpose answers the question as asked (what is measured and the perspective); "
                                        "'medium': it answers most of the question; 'low': it is only related (same data, a different question)")
    why: str = Field(description="One short sentence: what in the question this capability answers")


class FollowUp(BaseModel):
    kind: str = Field(description="What the follow-up asks for: 'records' for the records themselves (show, list, export the vulnerabilities "
                                  "of something); 'signal' to investigate, explain or drill into one of the signals listed; 'analysis' for a "
                                  "new analytical question (rank, compare, what needs attention, trends) not about one listed signal; 'view' "
                                  "to change the answer on screen (sort, narrow, chart)")
    signal: int | None = Field(default=None, description="For 'signal': the number of the listed signal it is about")
    confidence: str = Field(description="'high', 'medium' or 'low'")
    why: str = Field(description="One short sentence: what in the question decides it")


class Understanding(BaseModel):
    intent: str = Field(description="'question' for a specific question, 'discovery' for open-ended signal discovery, 'lookup' for listing records, "
                                    "'rank' for a ranked list of entities across the enterprise (e.g. top applications), 'drilldown' for one "
                                    "named entity in depth, 'compare' for comparing several entities")
    lens: str | None = Field(default=None, description="For rank/compare: 'remediation' when about remediation failure (aging, overdue, "
                                                       "SLA, not getting fixed), otherwise 'risk'")
    limit: int | None = Field(default=None, description="For rank: how many entities were asked for (top N)")
    domains: list[str] = Field(default_factory=list, description="Relevant domain keys")
    primary_domain: str | None = Field(default=None, description="Domain key of the main thing the question asks about (its subject). "
                                       "'Are there incidents connected to vulnerable servers?' is about incidents, so the SOC domain.")
    entity_terms: list[str] = Field(default_factory=list, description="Business terms that name entities")
    capability_picks: list[CapabilityPick] = Field(default_factory=list, description="Up to 3 catalog capabilities that answer the "
                                                   "question, best first, each with a confidence and why. Empty when none fits.")
    catalog_fit: str = Field(default="fits", description="'fits' when a capability answers the question as asked; 'partial' when the best "
                             "one answers only part of it; 'none' when no capability answers it (a capability that uses the same data but "
                             "measures something else, or answers from another perspective, is not a fit)")
    missing_capability: str = Field(default="", description="When catalog_fit is 'partial' or 'none': the analysis that would answer the "
                                    "question, in one phrase")
    # derived from the picks (see `settle`), not asked of the model
    capability_ids: SkipJsonSchema[list[str]] = Field(default_factory=list)
    set_aside_picks: SkipJsonSchema[list[dict[str, Any]]] = Field(default_factory=list)
    picked_by: SkipJsonSchema[str] = "language model"  # or "keyword rules", with why the model was not used
    follow_up: FollowUp | None = Field(default=None, description="Only when the conversation's signals are listed: how this follow-up "
                                       "relates to them")
    time_window_days: int | None = Field(default=None, description="Lookback in days if the user specified one")
    reasoning: str = Field(default="", description="One sentence on how the question was interpreted")


def settle(u: Understanding, catalog_ids: set[str], limit: int = 3) -> Understanding:
    """The capability ids the rules start from: the model's picks that exist, best first, without low-confidence ones.

    "No capability fits" (said by the model, or every pick being low confidence or unknown) leaves no ids: the question then
    goes to a dataset query instead of the nearest capability, and the gap is recorded for review.
    """
    if not u.capability_picks:  # a model (or an older response) that gave ids only
        u.capability_ids = [c for c in dict.fromkeys(u.capability_ids) if c in catalog_ids][:limit]
        return u
    fit = u.catalog_fit if u.catalog_fit in FITS else "fits"
    keep, aside = [], []
    for p in u.capability_picks:
        conf = p.confidence if p.confidence in CONFIDENCE else "medium"
        if p.id not in catalog_ids:
            aside.append({"id": p.id, "reason": "not in the catalog"})
        elif fit == "none":
            aside.append({"id": p.id, "reason": "the model found that no capability answers the question", "confidence": conf})
        elif conf == "low":
            aside.append({"id": p.id, "reason": "low confidence: related, but it answers a different question", "confidence": conf})
        elif p.id not in keep:
            keep.append(p.id)
    if not keep and fit != "none":
        fit = "none"
    u.catalog_fit, u.capability_ids, u.set_aside_picks = fit, keep[:limit], aside
    return u


class GeneratedSQL(BaseModel):
    sql: str = Field(description="A single read-only PostgreSQL SELECT using only the listed tables and columns")
    explanation: str = Field(description="One or two sentences explaining the query")


class DatasetFilterIn(BaseModel):
    field: str = Field(description="A listed field, or <referenced dataset>.<field>")
    op: str = Field(default="eq", description="eq, ne, gt, gte, lt, lte, in, not_in, between, contains, is_null, last_days, older_than_days")
    value: str | float | bool | list[str] | list[float] | None = Field(default=None, description="A value, a list for in/not_in/between, days for last_days")


class DatasetRelatedIn(BaseModel):
    dataset: str = Field(description="A related dataset")
    filters: list[DatasetFilterIn] = Field(default_factory=list, description="Conditions on the related dataset's own fields")
    ids: list[str] = Field(default_factory=list, description="Ids of specific related records")


class DatasetGroupIn(BaseModel):
    field: str
    bucket: str | None = Field(default=None, description="For time fields: day, week, month, quarter or year")


class DatasetMeasureIn(BaseModel):
    fn: str = Field(description="count, count_distinct, sum, avg, min, max or median")
    field: str | None = None
    since: str | None = Field(default=None, description="For a duration in days: the earlier time field")
    filters: list[DatasetFilterIn] = Field(default_factory=list, description="Measure only the records matching these")
    name: str | None = Field(default=None, description="Output column name, lower_snake_case, with the unit (median_days_to_fix)")


class DatasetQueryPlan(BaseModel):
    expressible: bool = Field(description="False only when no dataset query can answer the question")
    reason: str = Field(default="", description="When not expressible: what the dataset query cannot do")
    dataset: str | None = None
    output: str = Field(default="aggregate", description="table, count, aggregate or pivot")
    filters: list[DatasetFilterIn] = Field(default_factory=list)
    related: list[DatasetRelatedIn] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    fields: list[str] = Field(default_factory=list, description="table: the columns to show")
    group_by: list[DatasetGroupIn] = Field(default_factory=list, description="aggregate: the grouping; pivot: the rows")
    pivot_columns: DatasetGroupIn | None = Field(default=None, description="pivot: the field across the top")
    measures: list[DatasetMeasureIn] = Field(default_factory=list)
    sort: list[str] = Field(default_factory=list, description="Output columns, '-name' for descending")
    limit: int | None = None
    explanation: str = Field(default="", description="One or two sentences on what the query returns")

    def request(self) -> dict[str, Any]:
        def flt(fs: list[DatasetFilterIn]) -> list[dict[str, Any]]:
            return [{"field": f.field, "op": f.op, "value": f.value} for f in fs]

        def grp(g: DatasetGroupIn) -> Any:
            return {"field": g.field, "bucket": g.bucket} if g.bucket else g.field

        ms = [{k: v for k, v in {"fn": m.fn, "field": m.field, "since": m.since, "filters": flt(m.filters) or None, "as": m.name}.items() if v}
              for m in self.measures]
        req: dict[str, Any] = {"dataset": self.dataset, "output": self.output, "filters": flt(self.filters),
                               "related": [{"dataset": r.dataset, "filters": flt(r.filters), "ids": r.ids} for r in self.related],
                               "conditions": self.conditions, "sort": self.sort or None, "limit": self.limit}
        if self.output == "pivot":
            req.update(rows=[grp(g) for g in self.group_by], columns=grp(self.pivot_columns) if self.pivot_columns else None,
                       measure=ms[0] if ms else None)
        else:
            req.update(group_by=[grp(g) for g in self.group_by], measures=ms or None, fields=self.fields or None)
        return {k: v for k, v in req.items() if v not in (None, [], "")}


class Hypotheses(BaseModel):
    hypotheses: list[str] = Field(default_factory=list)


class FollowUps(BaseModel):
    questions: list[str] = Field(default_factory=list)


def resolve_provider(settings_llm: dict[str, Any] | None = None) -> tuple[str, str]:
    s = get_settings()
    cfg = settings_llm or {}
    provider = (cfg.get("provider") or s.llm_provider or "auto").lower()
    if provider == "auto":
        provider = next((p for p in ("anthropic", "openai", "openrouter") if _key_for(p)), "mock")
    if provider not in DEFAULT_MODELS or (provider != "mock" and not _key_for(provider)):
        provider = "mock"
    provider_model = s.openrouter_model if provider == "openrouter" else None
    model = cfg.get("model") or s.llm_model or provider_model or DEFAULT_MODELS[provider]
    if provider == "mock":
        model = DEFAULT_MODELS["mock"]
    return provider, model


def catalog_text(capabilities: list[dict[str, Any]]) -> str:
    """The catalog as the model sees it: what each capability measures, from which perspective, what it answers and its limits."""
    def short(x: Any, n: int) -> str:
        x = " ".join(str(x or "").split())
        return x if len(x) <= n else x[: n - 1].rsplit(" ", 1)[0] + "…"

    lines = []
    for c in capabilities:
        persp = c.get("analytics_type") or "descriptive"
        head = (f"- {c['id']} [{c['domain']}] {c['name']} ({persp}; results per {', '.join(c.get('dimensions') or []) or 'n/a'}): "
                f"{short(c.get('description'), 240)}")
        asks = list(dict.fromkeys([*(c.get("business_questions") or [])[:2], *(c.get("example_questions") or [])[:2]]))
        if asks:
            head += "\n  Answers: " + " | ".join(short(q, 110) for q in asks[:3])
        lim = (c.get("limitations") or [])[:1]
        if lim:
            head += "\n  Limits: " + short(lim[0], 160)
        lines.append(head)
    return "\n".join(lines)


class LLMClient:
    def __init__(self, settings_llm: dict[str, Any] | None = None) -> None:
        self.cfg = settings_llm or {}
        self.provider, self.model = resolve_provider(self.cfg)
        self.temperature = float(self.cfg.get("temperature", 0.1))
        self._chat = None

    @property
    def is_live(self) -> bool:
        return self.provider != "mock"

    def describe(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "live": self.is_live}

    # ------------------------------------------------------------------ live model
    def chat(self):
        if self._chat is None:
            s = get_settings()
            if self.provider == "anthropic":
                from langchain_anthropic import ChatAnthropic

                self._chat = ChatAnthropic(model=self.model, api_key=s.anthropic_api_key, temperature=self.temperature,
                                           max_tokens=2048, timeout=60)
            elif self.provider == "openai":
                from langchain_openai import ChatOpenAI

                self._chat = ChatOpenAI(model=self.model, api_key=s.openai_api_key, temperature=self.temperature, timeout=60)
            elif self.provider == "openrouter":
                from langchain_openai import ChatOpenAI

                # OpenRouter speaks the OpenAI chat API. The two headers are optional app attribution.
                self._chat = ChatOpenAI(model=self.model, api_key=s.openrouter_api_key, base_url=s.openrouter_base_url,
                                        temperature=self.temperature, max_tokens=2048, timeout=90,
                                        default_headers={"HTTP-Referer": s.app_base_url, "X-Title": "SecForce"})
            else:
                raise RuntimeError("Mock provider has no chat model")
        return self._chat

    def _structured(self, schema: type[BaseModel], system: str, user: str) -> BaseModel:
        # Tool calling works across every model OpenRouter routes to; strict JSON schema does not.
        kwargs = {"method": "function_calling"} if self.provider == "openrouter" else {}
        model = self.chat().with_structured_output(schema, **kwargs)
        return model.invoke([("system", system), ("user", user)])

    # ------------------------------------------------------------------ tasks
    def understand(self, question: str, domains: list[dict[str, Any]], capabilities: list[dict[str, Any]],
                   entities: list[dict[str, Any]], conversation: str | None = None) -> Understanding:
        """`conversation`: the signals already shown in this conversation, numbered; the model then also classifies the follow-up."""
        if self.is_live:
            try:
                ents = ", ".join(f"{e['name']} ({e['domain']})" for e in entities)
                doms = ", ".join(f"{d['key']} = {d['name']}" for d in domains)
                out = self._structured(Understanding, P.UNDERSTAND_SYSTEM,
                                       P.UNDERSTAND_USER.format(question=question, domains=doms, entities=ents,
                                                                catalog=catalog_text(capabilities))
                                       + (P.UNDERSTAND_FOLLOW_UP.format(conversation=conversation) if conversation else ""))
                return settle(out, {c["id"] for c in capabilities})
            except Exception as e:  # fall back to deterministic understanding
                log.warning("LLM understanding failed (%s); using rule-based fallback", type(e).__name__)
                u = self._mock_understand(question, domains, capabilities)
                u.picked_by = f"keyword rules ({self.provider} call failed: {type(e).__name__})"
                return u
        u = self._mock_understand(question, domains, capabilities)
        u.picked_by = "keyword rules (no language model configured)"
        return u

    def generate_sql(self, question: str, schema_context: str) -> GeneratedSQL | None:
        if not self.is_live:
            return None
        try:
            return self._structured(GeneratedSQL, P.SQL_SYSTEM, P.SQL_USER.format(question=question, schema=schema_context))
        except Exception as e:
            log.warning("LLM SQL generation failed: %s", type(e).__name__)
            return None

    def plan_dataset_query(self, question: str, catalog_text: str) -> DatasetQueryPlan | None:
        """A dataset query (typed parameters) for the question; preferred over generate_sql, which stays the last resort."""
        if not self.is_live:
            return None
        try:
            return self._structured(DatasetQueryPlan, P.DATASET_SYSTEM, P.DATASET_USER.format(question=question, catalog=catalog_text))
        except Exception as e:
            log.warning("LLM dataset query planning failed: %s", type(e).__name__)
            return None

    def hypotheses(self, capability: dict[str, Any], rows: list[dict[str, Any]], calculations: list[str]) -> list[str]:
        res = self._structured(Hypotheses, P.HYPOTHESES_SYSTEM,
                               P.HYPOTHESES_USER.format(name=capability.get("name"), rows=str(rows)[:3000], calcs="\n".join(calculations[-8:])))
        return [h for h in res.hypotheses if h][:3]

    def stream_narrative(self, question: str, insights: list[dict[str, Any]], mode: str) -> Iterator[str]:
        if self.is_live and insights:
            try:
                brief = P.insight_brief(insights)
                for chunk in self.chat().stream([("system", P.NARRATIVE_SYSTEM), ("user", P.NARRATIVE_USER.format(question=question or "Autonomous discovery", mode=mode, brief=brief))]):
                    text = chunk.content if isinstance(chunk.content, str) else "".join(
                        b.get("text", "") for b in chunk.content if isinstance(b, dict))
                    if text:
                        yield text
                return
            except Exception as e:
                log.warning("LLM narrative failed (%s); using template", type(e).__name__)
        text = P.template_narrative(question, insights, mode)
        for piece in re.findall(r"\S+\s*", text):
            yield piece

    def stream_view_narrative(self, question: str, views: list[dict[str, Any]]) -> Iterator[str]:
        """Short summary above an exploration view. Facts come only from the view."""
        if self.is_live and views:
            try:
                brief = P.view_brief(views[0])
                for chunk in self.chat().stream([("system", P.view_narrative_system(views[0])),
                                                 ("user", P.VIEW_NARRATIVE_USER.format(question=question, brief=brief))]):
                    text = chunk.content if isinstance(chunk.content, str) else "".join(
                        b.get("text", "") for b in chunk.content if isinstance(b, dict))
                    if text:
                        yield text
                return
            except Exception as e:
                log.warning("LLM view summary failed (%s); using template", type(e).__name__)
        for piece in re.findall(r"\S+\s*", P.template_view_narrative(views[0])):
            yield piece

    def follow_ups(self, question: str, insights: list[dict[str, Any]], capabilities: list[dict[str, Any]]) -> list[str]:
        out: list[str] = []
        used = {i.get("capability_id") for i in insights}
        doms = {i.get("domain") for i in insights}
        if insights:
            top = insights[0]
            ents = top.get("affected_entities") or []
            if ents and ents[0].get("name"):
                out.append(f"Show the evidence and history for {ents[0]['name']}")
        for c in capabilities:
            if c["id"] not in used and c["domain"] in doms and c.get("example_questions"):
                out.append(c["example_questions"][0])
            if len(out) >= 4:
                break
        if len(out) < 4:
            out.append("Are there related signals in other domains?")
        return out[:4]

    # ------------------------------------------------------------------ mock
    def _mock_understand(self, question: str, domains: list[dict[str, Any]], capabilities: list[dict[str, Any]]) -> Understanding:
        q = question.lower()
        words = set(re.findall(r"[a-z0-9\-]+", q))
        discovery = any(k in q for k in ("discover", "most significant", "analyze all", "analyse all", "top 10", "what should i know",
                                         "interesting signals", "anything unusual", "autonomous", "overview"))
        dom_scores = {}
        for d in domains:
            score = sum(2 if " " in k and k in q else (1 if k in words else 0) for k in d.get("keywords", []))
            if d["name"].lower() in q:
                score += 3
            if score:
                dom_scores[d["key"]] = score
        days = None
        m = re.search(r"(?:last|past|previous)\s+(\d+)\s+(day|week|month)", q)
        if m:
            days = int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
        ranked = []
        for c in capabilities:
            s = 0.0
            for kw in c.get("keywords", []):
                if " " in kw and kw in q:
                    s += 2.5
                elif kw in words:
                    s += 1.0
            for ex in c.get("example_questions", []):
                if ex.lower().rstrip("?") in q:
                    s += 10
            if c["name"].lower() in q:
                s += 5
            if c["domain"] in dom_scores:
                s *= 1.3
            if s > 0:
                ranked.append((s, c["id"]))
        ranked.sort(reverse=True)
        top_score = ranked[0][0] if ranked else 0
        cap_ids = [cid for s, cid in ranked if s >= max(2.0, top_score * 0.6)][:3]
        doms = sorted(dom_scores, key=lambda k: -dom_scores[k])
        if not doms and cap_ids:
            doms = list(dict.fromkeys(c["domain"] for c in capabilities if c["id"] in cap_ids))
        intent = "discovery" if discovery and not cap_ids[:1] else ("question" if cap_ids else ("discovery" if discovery else "lookup"))
        scores = dict((cid, sc) for sc, cid in ranked)
        picks = [CapabilityPick(id=cid, confidence="medium", why=f"keyword and example-question match (score {scores[cid]:.1f})") for cid in cap_ids]
        # keyword matching cannot judge that nothing fits: "unknown", so the rules still look for a capability of the asked perspective
        return Understanding(intent=intent, domains=doms, entity_terms=[], capability_ids=cap_ids, capability_picks=picks,
                             catalog_fit="fits" if cap_ids else "unknown", time_window_days=days,
                             reasoning=f"Keyword and catalog matching (mock provider): domains {doms or 'none'}, "
                                       f"capabilities {cap_ids or 'none'}.")
