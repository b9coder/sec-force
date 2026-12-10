"""Analytical function library used by playbook `python`, `stats` and `output` steps.

Functions are registered by name so playbooks (metadata) can reference them; adding a new
function makes it immediately available to every playbook.
"""
from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from secforce_agent.analytics.context import AnalysisContext
from secforce_agent.analytics.expressions import evaluate, render
from secforce_agent.analytics.scoring import CRITICALITY_IMPACT, score_signal

FUNCTIONS: dict[str, dict[str, Any]] = {}


def analytic_function(name: str, description: str, kind: str = "python"):
    def deco(fn: Callable[..., Any]):
        FUNCTIONS[name] = {"fn": fn, "description": description, "kind": kind}
        return fn

    return deco


def list_functions() -> list[dict[str, str]]:
    return [{"name": k, "description": v["description"], "kind": v["kind"]} for k, v in sorted(FUNCTIONS.items())]


def _num(v: Any) -> float | None:
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    return [{k: (None if (isinstance(v, float) and math.isnan(v)) else (v.item() if hasattr(v, "item") else v))
             for k, v in r.items()} for r in df.to_dict(orient="records")]


def _frame(ctx: AnalysisContext, name: str) -> pd.DataFrame:
    if name not in ctx.frames:
        raise KeyError(f"Frame '{name}' not available (was the producing step skipped?)")
    return ctx.frames[name]


# --------------------------------------------------------------------------- transforms
@analytic_function("derive_columns", "Add computed columns from safe row expressions, e.g. {ratio: 'a / b'}")
def derive_columns(ctx: AnalysisContext, input: str = "metrics", columns: dict[str, str] | None = None, output: str | None = None, **_):
    df = _frame(ctx, input).copy()
    for col, expr in (columns or {}).items():
        df[col] = [evaluate(expr, row) for row in df.to_dict(orient="records")]
        conv = pd.to_numeric(df[col], errors="coerce")
        if conv.notna().sum() == df[col].notna().sum():
            df[col] = conv
        ctx.calculations.append(f"{col} = {expr}")
    ctx.frames[output or input] = df
    return {"rows": len(df), "columns_added": list((columns or {}).keys())}


@analytic_function("window_comparison", "Compare inflow vs remediation across rolling windows (e.g. 30/60/90 days)")
def window_comparison(ctx: AnalysisContext, input: str = "metrics", windows: list[int] | None = None, output: str | None = None, **_):
    df = _frame(ctx, input).copy()
    windows = windows or [30, 60, 90]
    for w in windows:
        inflow, rem = f"inflow_{w}", f"remediated_{w}"
        if inflow in df and rem in df:
            df[f"remediation_ratio_{w}"] = np.where(df[inflow] > 0, df[rem] / df[inflow].replace(0, np.nan), np.nan)
            ctx.calculations.append(f"remediation_ratio_{w} = remediated_{w} / inflow_{w}")
    if "open_backlog" in df and "backlog_baseline" in df:
        df["backlog_change"] = df["open_backlog"] - df["backlog_baseline"]
        ctx.calculations.append("backlog_change = open_backlog - backlog_baseline (backlog at start of window)")
    short, long_ = f"remediation_ratio_{min(windows)}", f"remediation_ratio_{max(windows)}"
    if short in df and long_ in df:
        df["deteriorating"] = (df[short].fillna(0) < df[long_].fillna(0)) | (df.get("backlog_change", 0) > 0)
        ctx.calculations.append(f"deteriorating = {short} < {long_} OR backlog_change > 0")
    ctx.frames[output or input] = df
    return {"windows": windows, "rows": len(df)}


@analytic_function("population_stats", "Z-scores, medians and percentiles of metric columns across the peer population", kind="stats")
def population_stats(ctx: AnalysisContext, input: str = "metrics", columns: list[str] | None = None, output: str | None = None, **_):
    df = _frame(ctx, input).copy()
    summary = {}
    for col in columns or []:
        if col not in df:
            continue
        s = pd.to_numeric(df[col], errors="coerce")
        mean, std, med = s.mean(), s.std(ddof=0), s.median()
        df[f"{col}_z"] = (s - mean) / std if std and std > 0 else 0.0
        df[f"{col}_pct_rank"] = s.rank(pct=True)
        summary[col] = {"mean": _num(mean), "median": _num(med), "std": _num(std), "p90": _num(s.quantile(0.9)), "n": int(s.notna().sum())}
        ctx.calculations.append(f"{col}_z = ({col} - population mean {mean:.3g}) / std {std:.3g} over {int(s.notna().sum())} entities")
    ctx.values.setdefault("population", {}).update(summary)
    ctx.frames[output or input] = df
    return {"population": summary}


@analytic_function("filter_criteria", "Flag entities that meet the capability's detection criteria and rank them")
def filter_criteria(ctx: AnalysisContext, input: str = "metrics", criteria: str = "True", sort_by: str | None = None,
                    ascending: bool = False, top_n: int = 5, id_column: str | None = None, output: str = "flagged", **_):
    df = _frame(ctx, input)
    if ctx.scope_ids and id_column and id_column in df:
        df = df[df[id_column].astype(str).isin([str(x) for x in ctx.scope_ids])]
        ctx.calculations.append(f"Scope restricted to {len(ctx.scope_ids)} selected entities")
    mask = [bool(evaluate(criteria, row)) for row in df.to_dict(orient="records")] if len(df) else []
    flagged = df[pd.Series(mask, index=df.index, dtype=bool)] if len(df) else df
    if sort_by and sort_by in flagged:
        flagged = flagged.sort_values(sort_by, ascending=ascending, na_position="last")
    ctx.frames[output] = flagged
    ctx.frames[f"{output}_top"] = flagged.head(int(top_n))
    ctx.values["population_size"] = int(len(df))
    ctx.values["flagged_count"] = int(len(flagged))
    if id_column and id_column in flagged:
        ctx.values["flagged_ids"] = [str(x) for x in flagged.head(int(top_n))[id_column]]
        ctx.values["all_flagged_ids"] = [str(x) for x in flagged[id_column]]
    ctx.calculations.append(f"Detection criteria: {criteria} → {len(flagged)} of {len(df)} entities flagged")
    return {"flagged": int(len(flagged)), "population": int(len(df))}


@analytic_function("baseline_validation", "Check that flagged entities are worse than their own historical baseline (persistence)", kind="stats")
def baseline_validation(ctx: AnalysisContext, input: str = "flagged", pairs: list[list[str]] | None = None, **_):
    df = _frame(ctx, input)
    if not len(df) or not pairs:
        ctx.values.setdefault("persistence", 0.5)
        return {"persistence": ctx.values["persistence"]}
    worse = []
    for _, row in df.iterrows():
        checks = []
        for cur, base, direction in pairs:
            c, b = _num(row.get(cur)), _num(row.get(base))
            if c is None or b is None:
                continue
            checks.append(c > b if direction == "higher_is_worse" else c < b)
        if checks:
            worse.append(sum(checks) / len(checks))
    persistence = float(np.mean(worse)) if worse else 0.5
    ctx.values["persistence"] = persistence
    ctx.calculations.append(
        "Baseline validation: " + ", ".join(f"{c} vs {b} ({d.replace('_', ' ')})" for c, b, d in pairs)
        + f" → {persistence:.0%} of flagged entities are worse than their own baseline")
    return {"persistence": round(persistence, 3)}


# --------------------------------------------------------------------------- time series
def _trend_stats(points: pd.DataFrame, value: str, recent_periods: int, direction: str) -> dict[str, Any]:
    s = pd.to_numeric(points[value], errors="coerce").fillna(0.0)
    n = len(s)
    out: dict[str, Any] = {"n_periods": n}
    if n < 3:
        return out | {"slope": 0.0, "change_pct": 0.0, "persistence": 0.0, "z_last": 0.0}
    x = np.arange(n)
    slope = float(np.polyfit(x, s.values, 1)[0])
    rp = max(1, min(recent_periods, n // 2))
    recent, base = s.iloc[-rp:], s.iloc[:-rp]
    rmean, bmean = float(recent.mean()), float(base.mean()) if len(base) else 0.0
    change = (rmean - bmean) / bmean if bmean else (1.0 if rmean > 0 else 0.0)
    sign = 1 if direction == "up_is_bad" else -1
    diffs = np.sign(np.diff(s.values[-(rp + 1):])) * sign
    persistence = float((diffs > 0).mean()) if len(diffs) else 0.0
    std = float(base.std(ddof=0)) if len(base) > 1 else 0.0
    z_last = (rmean - bmean) / std if std > 0 else 0.0
    return out | {"slope": round(slope, 4), "recent_mean": round(rmean, 3), "baseline_mean": round(bmean, 3),
                  "change_pct": round(change, 4), "deterioration_pct": round(change * sign, 4),
                  "persistence": round(persistence, 3), "z_last": round(z_last * sign, 3)}


@analytic_function("series_trend", "Linear trend, recent-vs-baseline change and persistence for a time series", kind="stats")
def series_trend(ctx: AnalysisContext, input: str = "trend", period: str = "period", value: str = "value",
                 recent_periods: int = 4, direction: str = "up_is_bad", label: str | None = None, **_):
    df = _frame(ctx, input)
    if df.empty:
        return {"points": 0}
    if "series" in df.columns:
        df = df.groupby(period, as_index=False)[value].sum()
    df = df.sort_values(period)
    stats = _trend_stats(df, value, recent_periods, direction)
    pts = [{"period": str(r[period]), "value": _num(r[value])} for _, r in df.iterrows()]
    if "baseline" in _frame(ctx, input).columns:
        b = _frame(ctx, input).sort_values(period)
        for p, (_, r) in zip(pts, b.iterrows()):
            p["baseline"] = _num(r.get("baseline"))
    ctx.values["trend"] = {"points": pts, "label": label or ctx.capability.get("parameters", {}).get("trend_label") or value,
                           "direction": direction, **stats}
    ctx.calculations.append(
        f"Trend over {stats.get('n_periods')} periods: slope {stats.get('slope', 0):+.3g}/period, last {recent_periods} periods "
        f"avg {stats.get('recent_mean', 0):.3g} vs baseline {stats.get('baseline_mean', 0):.3g} ({stats.get('change_pct', 0):+.0%})")
    return {k: v for k, v in stats.items()}


@analytic_function("group_trend", "Per-group trend detection; flags groups whose recent periods deteriorate beyond a threshold", kind="stats")
def group_trend(ctx: AnalysisContext, input: str = "trend", group_column: str = "series", period: str = "period", value: str = "value",
                recent_periods: int = 4, direction: str = "up_is_bad", threshold_pct: float = 0.25, min_recent: float = 1.0,
                output: str = "flagged", label: str | None = None, **_):
    df = _frame(ctx, input)
    if df.empty:
        ctx.frames[output] = df
        ctx.values["flagged_count"] = 0
        return {"groups": 0}
    rows = []
    for g, sub in df.groupby(group_column):
        st = _trend_stats(sub.sort_values(period), value, recent_periods, direction)
        rows.append({"group": str(g), **st, "total": float(pd.to_numeric(sub[value], errors="coerce").sum())})
    res = pd.DataFrame(rows)
    flagged = res[(res["deterioration_pct"] >= threshold_pct) & (res["recent_mean"] >= min_recent)].sort_values("deterioration_pct", ascending=False)
    ctx.frames["group_stats"] = res
    ctx.frames[output] = flagged
    ctx.frames[f"{output}_top"] = flagged.head(int(ctx.params.get("top_n", 5)))
    ctx.values["flagged_count"] = int(len(flagged))
    ctx.values["population_size"] = int(len(res))
    ctx.values["flagged_ids"] = list(flagged.head(int(ctx.params.get("top_n", 5)))["group"])
    # overall series (for chart) + per-group series of top flagged group
    total = df.groupby(period, as_index=False)[value].sum().sort_values(period)
    stats = _trend_stats(total, value, recent_periods, direction)
    pts = [{"period": str(r[period]), "value": _num(r[value])} for _, r in total.iterrows()]
    if len(flagged):
        top_g = flagged.iloc[0]["group"]
        sub = df[df[group_column].astype(str) == top_g]
        tg = pd.Series(pd.to_numeric(sub[value], errors="coerce").values, index=sub[period].astype(str))
        for p in pts:
            p[str(top_g)] = _num(tg.get(p["period"]))
    ctx.values["trend"] = {"points": pts, "label": label or value, "direction": direction, **stats,
                           "series_keys": ["value"] + ([str(flagged.iloc[0]["group"])] if len(flagged) else [])}
    ctx.calculations.append(f"Group trend over {len(res)} groups ({group_column}); deterioration threshold {threshold_pct:+.0%} → {len(flagged)} flagged")
    return {"groups": len(res), "flagged": int(len(flagged))}


@analytic_function("distribution_shift", "Compare category shares between the current window and the baseline window", kind="stats")
def distribution_shift(ctx: AnalysisContext, input: str = "metrics", category_column: str = "category", current_column: str = "current_count",
                       baseline_column: str = "baseline_count", threshold_pp: float = 0.05, focus: list[str] | None = None,
                       output: str = "flagged", **_):
    df = _frame(ctx, input).copy()
    cur_total, base_total = df[current_column].sum(), df[baseline_column].sum()
    df["current_share"] = df[current_column] / cur_total if cur_total else 0
    df["baseline_share"] = df[baseline_column] / base_total if base_total else 0
    df["share_change_pp"] = df["current_share"] - df["baseline_share"]
    # chi-square style deviation per category
    exp_ = df["baseline_share"] * cur_total
    df["chi_component"] = np.where(exp_ > 0, (df[current_column] - exp_) ** 2 / exp_.replace(0, np.nan), 0)
    chi = float(df["chi_component"].sum())
    flagged = df[df["share_change_pp"] >= threshold_pp]
    if focus:
        flagged = flagged[flagged[category_column].isin(focus)]
    flagged = flagged.sort_values("share_change_pp", ascending=False)
    ctx.frames[input] = df
    ctx.frames[output] = flagged
    ctx.frames[f"{output}_top"] = flagged
    ctx.values.update(flagged_count=int(len(flagged)), population_size=int(len(df)), chi_square=round(chi, 2),
                      flagged_ids=[str(x) for x in flagged[category_column]])
    dof = max(1, len(df) - 1)
    ctx.values["deviation_z"] = round((chi - dof) / math.sqrt(2 * dof), 2)
    ctx.calculations.append(f"Distribution shift: χ² = {chi:.2f} over {len(df)} categories (dof {dof}); share change threshold {threshold_pp:+.0%}")
    return {"chi_square": round(chi, 2), "flagged": int(len(flagged))}


# --------------------------------------------------------------------------- reasoning
@analytic_function("llm_hypotheses", "Ask the LLM (or rules in mock mode) for hypotheses that need human validation", kind="llm")
def llm_hypotheses(ctx: AnalysisContext, input: str = "flagged_top", max_items: int = 3, **_):
    df = ctx.frames.get(input)
    if df is None or df.empty:
        return {"hypotheses": 0}
    hyps: list[str] = []
    if ctx.llm is not None and getattr(ctx.llm, "is_live", False):
        try:
            hyps = ctx.llm.hypotheses(ctx.capability, _records(df.head(5)), ctx.calculations)[:max_items]
        except Exception as e:  # LLM failures never break the deterministic analysis
            ctx.calculations.append(f"LLM hypothesis generation failed: {type(e).__name__}")
    if not hyps:
        hyps = _rule_hypotheses(ctx, df)[:max_items]
    ctx.hypotheses.extend(hyps)
    return {"hypotheses": len(hyps)}


def _rule_hypotheses(ctx: AnalysisContext, df: pd.DataFrame) -> list[str]:
    out = []
    cols = set(df.columns)
    if "team" in cols and df["team"].nunique() < len(df):
        t = df["team"].mode().iloc[0]
        out.append(f"Several flagged entities share the team '{t}'; capacity or process constraints in that team may be a common factor (correlation, not established cause).")
    if "criticality" in cols and (df["criticality"] == "critical").any():
        out.append("Critical-tier entities are among those flagged; change-freeze windows on critical systems could be delaying remediation (hypothesis — verify with change records).")
    if "business_unit" in cols and df["business_unit"].nunique() > 1:
        out.append("The pattern spans multiple business units, which suggests a shared upstream cause (tooling, vendor or campaign) rather than a local issue.")
    if not out:
        out.append(f"The flagged entities may share an operational dependency not captured in the current ontology; review {ctx.capability.get('name')} results with the owning teams.")
    return out


# --------------------------------------------------------------------------- output
def _fmt_value(v: Any, fmt: str | None) -> Any:
    n = _num(v)
    if n is None:
        return v
    return round(n, 4) if fmt in ("pct", "ratio") else round(n, 2)


def _severity(cfg: dict[str, Any], names: dict[str, Any], default: str) -> str:
    for rule in (cfg or {}).get("rules", []):
        try:
            if evaluate(rule["when"], names):
                return rule["level"]
        except Exception:
            continue
    return (cfg or {}).get("default", default)


@analytic_function("build_signal", "Assemble an evidence-backed candidate signal from flagged entities", kind="output")
def build_signal(ctx: AnalysisContext, input: str = "flagged", top_n: int | None = None, mode: str = "entity", **_):
    cap, p = ctx.capability, ctx.params
    flagged = ctx.frames.get(input, pd.DataFrame())
    if flagged is None or flagged.empty:
        ctx.stopped = ctx.stopped or "No entities met the detection criteria"
        return {"signals": 0}
    top_n = int(top_n or p.get("top_n", 5))
    top = flagged.head(top_n)
    id_col = p.get("id_column") or ("group" if mode == "group" else None)
    name_col = p.get("name_column") or id_col
    metrics_cfg: list[dict[str, Any]] = p.get("metrics", [])
    top_records = _records(top)
    top_row = top_records[0]

    affected = []
    for r in top_records:
        affected.append({
            "type": p.get("entity", "entity"),
            "id": str(r.get(id_col)) if id_col else None,
            "name": str(r.get(name_col)) if name_col else str(r.get(id_col)),
            "metrics": {m["label"]: _fmt_value(r.get(m["column"]), m.get("format")) for m in metrics_cfg if m["column"] in r},
        })

    trend = ctx.values.get("trend")
    sums = {f"sum_{c}": _num(flagged[c].sum()) for c in flagged.columns if pd.api.types.is_numeric_dtype(flagged[c])}
    names = {**top_row, **sums, "count": int(len(flagged)), "total": ctx.values.get("population_size", len(flagged)),
             "lookback_days": p.get("lookback_days", 90), "top": top_row, "trend": trend or {},
             "change_pct": (trend or {}).get("change_pct", 0.0), "chi_square": ctx.values.get("chi_square"),
             "pop": ctx.values.get("population", {}), "values": dict(ctx.values)}

    card_metrics = []
    for m in metrics_cfg:
        if m["column"] not in flagged:
            continue
        agg = m.get("aggregate", "top")
        col = pd.to_numeric(flagged[m["column"]], errors="coerce")
        val = {"sum": col.sum(), "mean": col.mean(), "max": col.max(), "min": col.min()}.get(agg, top_row.get(m["column"]))
        pop = ctx.values.get("population", {}).get(m["column"], {})
        card_metrics.append({"label": m["label"] + ("" if agg in ("sum", "mean", "max", "min") else f" ({top_row.get(name_col)})" if name_col else ""),
                             "value": _fmt_value(val, m.get("format")), "format": m.get("format", "number"),
                             "baseline": _fmt_value(pop.get("median"), m.get("format")) if pop else None,
                             "baseline_label": "Peer median" if pop else None})
    if trend and mode != "entity":
        card_metrics.insert(0, {"label": f"Change vs baseline ({trend.get('label')})", "value": trend.get("change_pct"),
                                "format": "pct_change", "baseline": trend.get("baseline_mean"), "baseline_label": "Baseline avg"})

    # Scoring inputs
    dev_col = p.get("deviation_column") or p.get("sort_by")
    z = ctx.values.get("deviation_z")
    if z is None and dev_col and f"{dev_col}_z" in flagged:
        z = _num(pd.to_numeric(top[f"{dev_col}_z"], errors="coerce").abs().mean())
    if z is None and trend:
        z = trend.get("z_last")
    bi = p.get("business_impact")
    crit_col = p.get("criticality_column", "criticality")
    if bi is None and crit_col in top:
        bi = float(np.mean([CRITICALITY_IMPACT.get(str(c), 0.5) for c in top[crit_col]]))
    evidence_cols = p.get("evidence_columns") or [c for c in flagged.columns if not c.endswith(("_pct_rank",))][:12]
    evidence_cols = [c for c in evidence_cols if c in flagged.columns]
    completeness = float(flagged[evidence_cols].notna().mean().mean()) if evidence_cols else 1.0
    persistence = ctx.values.get("persistence", (trend or {}).get("persistence", 0.5))
    severity = _severity(p.get("severity", {}), names, cap.get("default_severity", "medium"))
    raw_scores = {"severity": severity, "business_impact": bi if bi is not None else 0.5, "deviation_z": z or 0.0,
                  "persistence": persistence, "completeness": completeness,
                  "trend_change_pct": (trend or {}).get("deterioration_pct") if trend else None,
                  "sample_size": ctx.values.get("population_size", len(flagged)), "min_sample": p.get("min_rows", 3)}
    scored = score_signal(raw_scores)

    rec = p.get("recommended_action") or (cap.get("recommended_actions") or ["Review flagged entities with their owners."])[0]
    signal = {
        "capability_id": cap.get("id"), "capability_name": cap.get("name"), "domain": cap.get("domain"),
        "title": render(p.get("title", cap.get("name", "Signal")), names),
        "summary": render(p.get("summary", cap.get("description", "")), names),
        "severity": severity, "entity_type": p.get("entity"),
        "affected_entities": affected, "affected_count": int(len(flagged)),
        "metrics": card_metrics, "trend": trend,
        "evidence": {"columns": evidence_cols, "rows": _records(flagged[evidence_cols].head(25)), "row_count": int(len(flagged)),
                     "population": ctx.values.get("population_size"), "calculations": list(ctx.calculations)},
        "recommended_action": render(rec, names),
        "time_period": {"start": str(ctx.sql_params()["since"]), "end": str(ctx.as_of), "lookback_days": p.get("lookback_days", 90)},
        "methodology": cap.get("methodology", ""), "detection_criteria": cap.get("detection_criteria", ""),
        "scores": scored["components"], "priority": scored["priority"], "confidence": scored["confidence"],
        "confidence_label": scored["confidence_label"], "classification": scored["classification"],
        "hypotheses": list(ctx.hypotheses), "relationships": list(ctx.relationships_used),
    }
    ctx.signals.append(signal)
    return {"signals": 1, "severity": severity, "confidence": scored["confidence"], "priority": scored["priority"]}


@analytic_function("trend_gate", "Turn a single deteriorating time series into a flagged signal when it crosses the threshold", kind="stats")
def trend_gate(ctx: AnalysisContext, threshold_pct: float = 0.2, label: str = "All entities", output: str = "flagged", **_):
    t = ctx.values.get("trend") or {}
    det = float(t.get("deterioration_pct") or 0.0)
    row = {"group": label, "recent_mean": t.get("recent_mean"), "baseline_mean": t.get("baseline_mean"),
           "change_pct": t.get("change_pct"), "deterioration_pct": det, "slope": t.get("slope"), "persistence": t.get("persistence")}
    flagged = pd.DataFrame([row]) if det >= float(threshold_pct) else pd.DataFrame(columns=list(row))
    ctx.frames[output] = flagged
    ctx.frames[f"{output}_top"] = flagged
    ctx.values.update(flagged_count=int(len(flagged)), population_size=int(t.get("n_periods") or 0))
    ctx.calculations.append(f"Trend gate: deterioration {det:+.0%} vs threshold {float(threshold_pct):+.0%} → {'flagged' if len(flagged) else 'not flagged'}")
    return {"deterioration_pct": det, "flagged": int(len(flagged))}
