"""Playbook step types backed by the Agent Intelligence Studio registries and the secure Python sandbox."""
from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from secforce_agent.analytics.context import AnalysisContext


def run_registry_step(stype: str, step: dict[str, Any], ctx: AnalysisContext, scope: dict[str, Any],
                      resolve: Callable[[Any, dict[str, Any]], Any]) -> tuple[Any, str]:
    db = ctx.executor.db
    if stype == "query":
        from secforce_shared.studio.queries import run_query

        params = resolve(step.get("params") or {}, scope)
        out = run_query(db, ctx.executor, step["query_key"], params, purpose=f"{ctx.capability.get('id')}: {step.get('name', step.get('id'))}")
        ctx.frames[step.get("output", step.get("id", "result"))] = _frame(out["rows"], out["columns"])
        ctx.values.setdefault("query_versions", {})[out["query"]["key"]] = out["query"]["version"]
        return {"rows": out["row_count"], "query": out["query"], "query_index": len(ctx.executor.log) - 1}, "ok"
    if stype == "metric":
        from secforce_shared.studio.metrics import compute_metric

        subject = resolve(step.get("subject_ids"), scope) if step.get("subject_ids") else (ctx.scope_ids if step.get("subject") else None)
        out = compute_metric(db, ctx.executor, step["metric_key"], dimension=step.get("dimension"), filters=resolve(step.get("filters") or {}, scope),
                             window_days=step.get("window_days") or ctx.params.get("lookback_days"), subject_ids=subject or None,
                             trend=step.get("trend"), as_of=ctx.as_of, purpose=f"{ctx.capability.get('id')}: {step.get('name', step.get('id'))}")
        ctx.frames[step.get("output", step.get("id", "metric"))] = pd.DataFrame(out["rows"])
        ctx.values.setdefault("metric_versions", {})[out["metric"]["key"]] = out["metric"]["version"]
        ctx.calculations.append(f"{out['metric']['name']} (metric v{out['metric']['version']}): {out['metric']['definition']}")
        status = "ok" if out["validation"]["ok"] else "warning"
        return {"rows": out["row_count"], "metric": out["metric"], "validation": out["validation"], "query_index": len(ctx.executor.log) - 1}, status
    if stype == "sandbox":
        from secforce_agent.sandbox import run_python

        inputs = {name: ctx.frames[name] for name in step.get("inputs") or [] if name in ctx.frames}
        params = resolve(step.get("params") or {}, scope)
        run_ctx = getattr(ctx.executor, "run_context", None) or {}
        lim = (run_ctx.get("policy") or {}).get("python") or {}
        if lim and not lim.get("enabled", True):
            return {"skipped": "Python execution is disabled by policy"}, "skipped"
        res = run_python(step.get("code") or "", inputs, params, purpose=f"{ctx.capability.get('id')}: {step.get('name', step.get('id'))}",
                         origin="registered", limits={k: lim.get(k) for k in ("timeout_seconds", "memory_mb")} if lim else None,
                         allowed_modules=lim.get("allowed_libraries") if lim else None, db=db,
                         investigation_id=run_ctx.get("investigation_id"), plan_id=run_ctx.get("plan_id"))
        ctx.values.setdefault("sandbox_runs", []).append({"id": res.execution_id, "status": res.status, "step": step.get("id"),
                                                          "duration_ms": res.duration_ms, "code_sha256": res.code_sha256[:16]})
        if not res.ok:
            from secforce_agent.playbooks.engine import PlaybookError

            raise PlaybookError(f"sandboxed analysis failed ({res.status}): {res.error}")
        result = res.result or {}
        for name, fr in (result.get("frames") or {}).items():
            ctx.frames[name] = _frame(fr.get("rows") or [], fr.get("columns") or [])
        for k, v in (result.get("values") or {}).items():
            ctx.values[k] = v
        for c in result.get("calculations") or []:
            ctx.calculations.append(str(c))
        return {"sandbox_execution": res.execution_id, "duration_ms": res.duration_ms, "frames": list((result.get("frames") or {}).keys()),
                "values": list((result.get("values") or {}).keys())}, "ok"
    if stype == "approval":
        ctx.values.setdefault("approvals", []).append({"step": step.get("id"), "reason": step.get("reason") or step.get("name")})
        return {"requires_human_approval": True, "reason": step.get("reason") or step.get("name")}, "ok"
    raise ValueError(f"unsupported registry step '{stype}'")


def _frame(rows: list[dict[str, Any]], columns: list[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=columns or None)
    for col in df.columns:
        if df[col].dtype == object:
            conv = pd.to_numeric(df[col], errors="coerce")
            if conv.notna().sum() == df[col].notna().sum() and df[col].notna().any():
                df[col] = conv
    return df
