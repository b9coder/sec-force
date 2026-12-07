"""Playbook execution engine.

A playbook is an ordered list of typed steps stored as metadata. The same engine runs
playbooks for chat questions, autonomous discovery, scheduled jobs and catalog tests.

Step types
  relationship  resolve ontology relationships through the relationship execution layer
  sql           execute a (validated, read-only) query; query can be inline or a $reference
  python        call a registered analytic function
  stats         call a registered statistical function
  condition     evaluate a safe expression; stop or skip ahead when false
  validate      data-quality gates (row counts, completeness, required columns)
  llm           LLM reasoning (hypotheses only; never treated as a verified finding)
  output        build structured candidate signals
  query         run a published approved query template from the Data & Query Registry
  metric        compute a published metric from the Metric Registry (exact version recorded)
  sandbox       run SME-authored Python in the isolated sandbox (no network, no secrets, resource limits)
  approval      declare a human-approval checkpoint (enforced by the plan review step of the agent)
"""
from __future__ import annotations

import time
from copy import deepcopy
from datetime import date
from typing import Any

import pandas as pd

from secforce_agent.analytics.context import AnalysisContext
from secforce_agent.analytics.expressions import evaluate
from secforce_agent.analytics import diagnostics as _diagnostics  # noqa: F401  (registers diagnostic output functions)
from secforce_agent.analytics import perspectives as _perspectives  # noqa: F401  (registers predictive and prescriptive functions)
from secforce_agent.analytics import threat_intel as _threat_intel  # noqa: F401  (registers the KEV/EPSS ranking factor)
from secforce_agent.analytics.functions import FUNCTIONS
from secforce_shared.data_access.asof import get_as_of  # noqa: F401  (re-exported)
from secforce_shared.data_access.sql_validator import SQLValidationError
from secforce_shared.ontology.service import RelationshipError

STEP_TYPES = ["relationship", "sql", "python", "stats", "condition", "validate", "llm", "output", "query", "metric", "sandbox", "approval"]


class PlaybookError(RuntimeError):
    pass


def _lookup(path: str, scope: dict[str, Any]) -> Any:
    cur: Any = scope
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def resolve_refs(value: Any, scope: dict[str, Any]) -> Any:
    if isinstance(value, str) and value.startswith("$") and not value.startswith("$$"):
        return _lookup(value[1:], scope)
    if isinstance(value, dict):
        return {k: resolve_refs(v, scope) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_refs(v, scope) for v in value]
    return value


def merge_params(playbook: dict[str, Any], capability: dict[str, Any], overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    params = deepcopy(playbook.get("parameters") or {})
    params.update(deepcopy(capability.get("parameters") or {}))
    params.update({k: v for k, v in (overrides or {}).items() if v is not None})
    return params


def run_playbook(playbook: dict[str, Any], ctx: AnalysisContext) -> AnalysisContext:
    steps: list[dict[str, Any]] = playbook.get("steps") or []
    idx = 0
    skip_to: str | None = None
    while idx < len(steps):
        step = steps[idx]
        idx += 1
        sid = step.get("id") or f"step{idx}"
        if skip_to and sid != skip_to:
            ctx.steps.append(_record(step, sid, "skipped", 0, {"reason": f"skipped to {skip_to}"}))
            continue
        skip_to = None
        if ctx.stopped:
            ctx.steps.append(_record(step, sid, "skipped", 0, {"reason": ctx.stopped}))
            continue
        scope = {"capability": ctx.capability, "params": ctx.params, "values": ctx.values, "scope_ids": ctx.scope_ids or []}
        deps = step.get("depends_on") or []
        if deps:  # a step runs only when every step it depends on produced a result
            done = {r["id"]: r["status"] for r in ctx.steps}
            unmet = [d for d in deps if done.get(d) not in ("ok", "warning")]
            if unmet:
                ctx.steps.append(_record(step, sid, "skipped", 0, {"reason": f"dependency not satisfied: {', '.join(unmet)}"}))
                continue
        if step.get("when"):
            try:
                if not evaluate(step["when"], {**ctx.params, **ctx.values}):
                    ctx.steps.append(_record(step, sid, "skipped", 0, {"reason": f"condition false: {step['when']}"}))
                    continue
            except Exception as e:
                ctx.steps.append(_record(step, sid, "skipped", 0, {"reason": f"condition error: {e}"}))
                continue
        t0 = time.perf_counter()
        if ctx.emit:
            ctx.emit("playbook_step", {"capability_id": ctx.capability.get("id"), "step": sid, "name": step.get("name", sid), "type": step.get("type")})
        try:
            result, status = _run_step(step, ctx, scope)
            if isinstance(result, dict) and result.get("_skip_to"):
                skip_to = result.pop("_skip_to")
        except (SQLValidationError, RelationshipError, PlaybookError, KeyError, ValueError) as e:
            if step.get("optional"):
                result, status = {"warning": str(e)[:300]}, "warning"
            else:
                ctx.steps.append(_record(step, sid, "failed", _ms(t0), {"error": str(e)[:500]}))
                ctx.stopped = f"Step '{step.get('name', sid)}' failed: {str(e)[:200]}"
                raise PlaybookError(ctx.stopped) from e
        except Exception as e:  # database errors etc.
            if step.get("optional"):
                result, status = {"warning": f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"}, "warning"
            else:
                ctx.steps.append(_record(step, sid, "failed", _ms(t0), {"error": f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"}))
                ctx.stopped = f"Step '{step.get('name', sid)}' failed"
                raise PlaybookError(f"{ctx.stopped}: {type(e).__name__}: {str(e).splitlines()[0][:200]}") from e
        ctx.steps.append({**_record(step, sid, status, _ms(t0), result), **_call_record(step, scope)})
    return ctx


PYTHON_STEP_TYPES = ("python", "stats", "output", "llm")


def call_spec(step: dict[str, Any], scope: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """The registered analytic function a Python-family step calls, and its resolved arguments."""
    fname = step.get("function") or {"llm": "llm_hypotheses", "output": "build_signal"}.get(step.get("type"))
    args = resolve_refs(step.get("args") or {}, scope)
    if step.get("input"):
        args.setdefault("input", step["input"])
    if step.get("output"):
        args.setdefault("output", step["output"])
    return fname, {k: v for k, v in args.items() if v is not None}


def _call_record(step: dict[str, Any], scope: dict[str, Any]) -> dict[str, Any]:
    """What the execution trail shows for a step: the function and arguments of Python steps, the query of SQL steps."""
    if step.get("type") in PYTHON_STEP_TYPES:
        try:
            fname, args = call_spec(step, scope)
        except Exception:  # never let the trail break a run
            return {}
        return {"function": fname, "args": args}
    if step.get("type") == "sandbox":
        return {"function": "sandbox", "code_origin": "playbook"}
    return {}


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def _record(step: dict[str, Any], sid: str, status: str, ms: int, output: Any) -> dict[str, Any]:
    return {"id": sid, "type": step.get("type"), "name": step.get("name", sid), "description": step.get("description", ""),
            "status": status, "duration_ms": ms, "output": output}


def _run_step(step: dict[str, Any], ctx: AnalysisContext, scope: dict[str, Any]) -> tuple[Any, str]:
    stype = step.get("type")
    if stype == "relationship":
        return _relationship_step(step, ctx, scope)
    if stype == "sql":
        query = resolve_refs(step.get("query"), scope)
        if not query:
            if step.get("optional"):
                return {"skipped": "no query configured"}, "skipped"
            raise PlaybookError("SQL step has no query")
        params = ctx.sql_params()
        params.update(resolve_refs(step.get("params") or {}, scope))
        if ctx.population:
            from secforce_shared.data_access.population import restrict

            query, extra, changed = restrict(query, ctx.population)
            if changed:
                params.update(extra)
                ctx.values["population_restricted"] = True
                note = f"Restricted to {ctx.population['label']} ({', '.join(sorted(ctx.population['tables']))})"
                if note not in ctx.calculations:
                    ctx.calculations.append(note)
        for k, v in list(params.items()):
            if v is None and k in ("ids",):
                params[k] = []
        res = ctx.executor.run(query, params, purpose=f"{ctx.capability.get('id')}: {step.get('name', step.get('id'))}",
                               max_rows=int(ctx.params.get("max_rows", 5000)))
        df = res.to_frame()
        for col in df.columns:  # numeric strings from Decimal etc.
            if df[col].dtype == object:
                conv = pd.to_numeric(df[col], errors="coerce")
                if conv.notna().sum() == df[col].notna().sum() and df[col].notna().any():
                    df[col] = conv
        ctx.frames[step.get("output", step.get("id", "result"))] = df
        return {"rows": res.row_count, "columns": res.columns, "truncated": res.truncated, "duration_ms": res.duration_ms,
                "query_index": len(ctx.executor.log) - 1}, "ok"
    if stype in PYTHON_STEP_TYPES:
        fname, args = call_spec(step, scope)
        if fname not in FUNCTIONS:
            raise PlaybookError(f"Unknown analytic function '{fname}'")
        return FUNCTIONS[fname]["fn"](ctx, **args), "ok"
    if stype == "condition":
        names = {**ctx.params, **ctx.values}
        ok = bool(evaluate(step["expression"], names))
        if ok:
            return {"result": True}, "ok"
        action = step.get("else", "stop")
        if action == "stop":
            ctx.stopped = resolve_refs(step.get("message"), scope) or f"Condition not met: {step['expression']}"
            return {"result": False, "action": "stop"}, "ok"
        if action.startswith("skip_to:"):
            return {"result": False, "_skip_to": action.split(":", 1)[1]}, "ok"
        return {"result": False}, "ok"
    if stype == "validate":
        return _validate_step(step, ctx, scope)
    if stype in ("query", "metric", "sandbox", "approval"):
        from secforce_agent.playbooks.registry_steps import run_registry_step

        return run_registry_step(stype, step, ctx, scope, resolve_refs)
    raise PlaybookError(f"Unsupported step type '{stype}'")


def _relationship_step(step: dict[str, Any], ctx: AnalysisContext, scope: dict[str, Any]) -> tuple[Any, str]:
    if ctx.ontology is None:
        return {"skipped": "ontology unavailable"}, "skipped"
    rels = resolve_refs(step.get("relationships"), scope) or ctx.capability.get("required_relationships") or []
    source_ids = resolve_refs(step.get("source_ids"), scope)
    limit = int(step.get("limit", 200))
    out = []
    for rk in rels:
        res = ctx.ontology.execute_relationship(ctx.executor, rk, source_ids=source_ids, limit=limit,
                                                purpose=f"{ctx.capability.get('id')}: resolve {rk}", population=ctx.population)
        rel = res["relationship"]
        entry = {**rel, "rows": res["row_count"], "truncated": res["truncated"], "sample": res["rows"][:3]}
        out.append(entry)
        if not any(r["key"] == rel["key"] for r in ctx.relationships_used):
            ctx.relationships_used.append({k: rel[k] for k in ("key", "name", "source", "target", "cardinality")} | {"rows_resolved": res["row_count"]})
        if step.get("output"):
            ctx.frames[f"{step['output']}_{rel['name'].lower()}"] = pd.DataFrame(res["rows"])
    return {"relationships": out}, "ok"


def _validate_step(step: dict[str, Any], ctx: AnalysisContext, scope: dict[str, Any]) -> tuple[Any, str]:
    rules = resolve_refs(step.get("rules") or {}, scope)
    df = ctx.frames.get(step.get("input", "metrics"))
    issues = []
    if df is None:
        issues.append("input frame missing")
        df = pd.DataFrame()
    min_rows = int(rules.get("min_rows", 1) or 1)
    if len(df) < min_rows:
        issues.append(f"only {len(df)} rows (minimum {min_rows})")
    req = rules.get("required_columns") or []
    missing = [c for c in req if c not in df.columns]
    if missing:
        issues.append(f"missing columns {missing}")
    completeness = float(df.notna().mean().mean()) if len(df) else 0.0
    ctx.values["completeness"] = completeness
    if completeness < float(rules.get("min_completeness", 0.5)):
        issues.append(f"completeness {completeness:.0%} below threshold")
    if issues and rules.get("on_fail", "stop") == "stop":
        ctx.stopped = "Data validation failed: " + "; ".join(issues)
        return {"passed": False, "issues": issues, "completeness": round(completeness, 3)}, "ok"
    return {"passed": not issues, "issues": issues, "completeness": round(completeness, 3)}, ("ok" if not issues else "warning")


