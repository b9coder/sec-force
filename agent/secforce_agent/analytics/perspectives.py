"""Predictive and prescriptive analytic functions for playbooks.

Predictive functions only produce a prediction that passed a backtest on held-out history. They report the method,
the horizon, an interval for the estimate and the backtest error. When the backtest fails, or there is too little
history, they produce no prediction and say why. Prescriptive functions rank actions with a transparent score. Each
recommendation carries why it is recommended, the evidence behind it and the constraints that apply.

Every function here is deterministic: the same data gives the same result (bootstrap simulations use a fixed seed).
No language model is involved. Hypotheses from a model stay in the separate `hypotheses` list of a signal and are
never turned into a prediction or a recommendation.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from secforce_agent.analytics.context import AnalysisContext
from secforce_agent.analytics.expressions import evaluate, render
from secforce_agent.analytics.functions import _frame, _num, _records, analytic_function, build_signal

Z = {0.8: 1.2816, 0.9: 1.6449, 0.95: 1.96}


def _z(level: float) -> float:
    return Z.get(round(float(level), 2), 1.2816)


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


# =============================================================================== predictive
def _fit_linear(y: np.ndarray) -> tuple[float, float, float]:
    """Least-squares slope, intercept and residual standard error of y over 0..n-1."""
    x = np.arange(len(y), dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    resid = y - (slope * x + intercept)
    dof = max(len(y) - 2, 1)
    return float(slope), float(intercept), float(math.sqrt(float((resid ** 2).sum()) / dof))


def _linear_forecast(y: np.ndarray, h: int, z: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(y)
    slope, intercept, se = _fit_linear(y)
    x = np.arange(n, dtype=float)
    xs = np.arange(n, n + h, dtype=float)
    sxx = float(((x - x.mean()) ** 2).sum()) or 1.0
    mean = slope * xs + intercept
    half = z * se * np.sqrt(1 + 1 / n + (xs - x.mean()) ** 2 / sxx)
    return mean, mean - half, mean + half


def _naive_forecast(y: np.ndarray, h: int, z: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    d = np.diff(y)
    se = float(np.std(d, ddof=1)) if len(d) > 1 else 0.0
    mean = np.repeat(y[-1], h).astype(float)
    half = z * se * np.sqrt(np.arange(1, h + 1))
    return mean, mean - half, mean + half


METHODS = {"linear trend": _linear_forecast, "no change (naive)": _naive_forecast}


def _mape(actual: np.ndarray, pred: np.ndarray) -> float:
    denom = np.maximum(np.abs(actual), 1.0)  # counts can be 0: an error of 1 on a zero is 100%
    return float(np.mean(np.abs(actual - pred) / denom))


def _forecast_backtest(out: pd.DataFrame, n_ok: int) -> dict[str, Any]:
    ok = out[out["validated"]] if len(out) and "validated" in out else out.iloc[0:0]
    err = float(ok["backtest_mape"].median()) if len(ok) else None
    cov = float(ok["interval_coverage"].mean()) if len(ok) else None
    return {"series": int(len(out)), "validated": n_ok, "passed": n_ok > 0, "median_error": round(err, 3) if err is not None else None,
            "interval_coverage": round(cov, 2) if cov is not None else None,
            # how much the backtest supports the forecast, 0..1: low error and intervals that held
            "quality": round(max(0.0, 1 - err) * 0.6 + cov * 0.4, 3) if err is not None else 0.0}


@analytic_function("forecast_series", "Forecast each time series with the method that wins a holdout backtest; intervals and backtest error per series", kind="stats")
def forecast_series(ctx: AnalysisContext, input: str = "series", group_column: str = "series", name_column: str | None = None,
                    period: str = "period", value: str = "value", horizon: int = 3, holdout: int = 3, interval: float = 0.8,
                    min_periods: int = 8, max_mape: float = 0.3, min_coverage: float = 0.5, period_days: int = 30, output: str = "forecast",
                    extra_columns: list[str] | None = None, **_):
    """One row per series: current value, forecast at the horizon with an interval, the chosen method and its backtest.

    The backtest refits every candidate method on the history without its last `holdout` periods, forecasts them and
    compares with what happened (mean absolute percentage error, and how often the interval held the actual value).
    The method with the lower backtest error is used on the full history. A series is `validated` when it has
    `min_periods` periods, the chosen method's backtest error is at most `max_mape` and its interval held at least
    `min_coverage` of the held-out values (so the stated uncertainty was honest on the past).
    """
    df = _frame(ctx, input).copy()
    if df.empty:
        ctx.frames[output] = pd.DataFrame()
        ctx.values.update(validated_count=0, forecast_count=0)
        return {"series": 0}
    if group_column not in df:
        df[group_column] = "All"
    z = _z(interval)
    rows, failed = [], []
    extra = [c for c in extra_columns or [] if c in df]
    for g, part in df.sort_values(period).groupby(group_column, sort=False):
        y = pd.to_numeric(part[value], errors="coerce").fillna(0).to_numpy(dtype=float)
        name = part[name_column].iloc[-1] if name_column and name_column in part else g
        base = {group_column: g, "name": name, "n_periods": len(y), "current": float(y[-1]) if len(y) else None,
                **{c: part[c].iloc[-1] for c in extra}}
        if len(y) < max(min_periods, holdout + 4):
            failed.append(f"{name}: {len(y)} periods of history, {max(min_periods, holdout + 4)} needed")
            rows.append({**base, "validated": False, "reason": "not enough history"})
            continue
        train, test = y[:-holdout], y[-holdout:]
        scores = {}
        for m, fn in METHODS.items():
            mean, lo, hi = fn(train, holdout, z)
            scores[m] = {"mape": _mape(test, mean), "coverage": float(np.mean((test >= lo) & (test <= hi)))}
        method = min(scores, key=lambda m: scores[m]["mape"])
        mean, lo, hi = METHODS[method](y, horizon, z)
        f, fl, fh = float(mean[-1]), float(max(lo[-1], 0.0)), float(max(hi[-1], 0.0))
        cur = float(y[-1])
        err_ok, cov_ok = scores[method]["mape"] <= max_mape, scores[method]["coverage"] >= min_coverage
        ok = err_ok and cov_ok
        reason = "" if ok else ("backtest error above limit" if not err_ok else "interval missed the held-out values")
        if not err_ok:
            failed.append(f"{name}: backtest error {_pct(scores[method]['mape'])} above the {_pct(max_mape)} limit")
        elif not cov_ok:
            failed.append(f"{name}: the {interval:.0%} interval held only {_pct(scores[method]['coverage'])} of the held-out values ({_pct(min_coverage)} needed)")
        rows.append({**base, "forecast": round(max(f, 0.0), 2), "low": round(fl, 2), "high": round(fh, 2),
                     "change": round(f - cur, 2), "growth_pct": round((f - cur) / cur, 4) if cur else None,
                     "low_growth_pct": round((fl - cur) / cur, 4) if cur else None,
                     "method": method, "backtest_mape": round(scores[method]["mape"], 4),
                     "naive_mape": round(scores["no change (naive)"]["mape"], 4), "interval_coverage": round(scores[method]["coverage"], 2),
                     "validated": bool(ok), "reason": reason})
    out = pd.DataFrame(rows)
    ctx.frames[output] = out
    n_ok = int(out["validated"].sum()) if len(out) else 0
    last = pd.to_datetime(df[period]).max()
    target = (last + timedelta(days=int(period_days) * int(horizon))).date() if pd.notna(last) else None
    ctx.values.update(validated_count=n_ok, forecast_count=int(len(out)), prediction_validated=n_ok > 0,
                      prediction_meta={"kind": "forecast", "horizon": f"{horizon} periods of {period_days} days", "target_date": str(target) if target else None,
                                       "interval_level": interval, "holdout_periods": holdout, "max_error": max_mape, "min_coverage": min_coverage,
                                       "backtest": _forecast_backtest(out, n_ok),
                                       "methods": list(METHODS), "not_validated": failed[:20]})
    ctx.calculations.append(f"Forecast: per series, linear trend and no-change methods backtested on the last {holdout} periods; "
                            f"the lower-error method is used; {interval:.0%} prediction intervals; {n_ok} of {len(out)} series validated "
                            f"(backtest error ≤ {_pct(max_mape)} and interval coverage ≥ {_pct(min_coverage)}).")
    return {"series": int(len(out)), "validated": n_ok, "not_validated": failed[:10]}


def _km(durations: np.ndarray, observed: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Kaplan-Meier survival of time-to-fix: (times, S(t) just after each time)."""
    order = np.argsort(durations)
    d, e = durations[order], observed[order]
    times = np.unique(d[e == 1])
    s, surv = 1.0, []
    for t in times:
        at_risk = float((d >= t).sum())
        events = float(((d == t) & (e == 1)).sum())
        s *= (1 - events / at_risk) if at_risk else 1.0
        surv.append(s)
    return times, np.array(surv)


def _surv_at(times: np.ndarray, surv: np.ndarray, t: float) -> float:
    if not len(times):
        return 1.0
    i = np.searchsorted(times, t, side="right") - 1
    return 1.0 if i < 0 else float(surv[i])


def _breach_probs(hist: pd.DataFrame, items: pd.DataFrame, ref: pd.Timestamp, group: str, min_group: int) -> np.ndarray:
    """P(not fixed by the due date | still open now) for each item, from time-to-fix survival estimated on what was known at `ref`."""
    known = hist[hist["detected_at"] <= ref].copy()
    fixed = known["remediated_at"].notna() & (known["remediated_at"] <= ref)
    dur = np.where(fixed, (known["remediated_at"] - known["detected_at"]).dt.total_seconds() / 86400,
                   (ref - known["detected_at"]).dt.total_seconds() / 86400)
    known = known.assign(_dur=np.maximum(dur, 0.0), _obs=fixed.astype(int))
    curves = {"_all": _km(known["_dur"].to_numpy(), known["_obs"].to_numpy())}
    for g, part in known.groupby(group):
        if len(part) >= min_group:
            curves[g] = _km(part["_dur"].to_numpy(), part["_obs"].to_numpy())
    out = []
    for _, r in items.iterrows():
        t, s = curves.get(r[group], curves["_all"])
        age = max((ref - r["detected_at"]).total_seconds() / 86400, 0.0)
        due = max((r["sla_due_at"] - r["detected_at"]).total_seconds() / 86400, age)
        sa = _surv_at(t, s, age)
        out.append(min(1.0, _surv_at(t, s, due) / sa) if sa > 0 else 1.0)
    return np.array(out, dtype=float)


@analytic_function("breach_probability", "Probability that each open vulnerability misses its SLA, from backtested time-to-fix survival; expected breaches per entity", kind="stats")
def breach_probability(ctx: AnalysisContext, input: str = "vulns", entity_column: str = "application_id", name_column: str = "name",
                       group: str = "severity", horizon_days: int = 30, backtest_days: int = 90, min_group: int = 20, min_backtest: int = 20,
                       interval: float = 0.8, output: str = "metrics", extra_columns: list[str] | None = None, **_):
    """For vulnerabilities still open and due within the horizon: P(breach) = S(due) / S(age), where S is the
    Kaplan-Meier survival of time-to-fix for the same severity (open findings are censored). The method is backtested
    by rewinding `backtest_days`: the items open then and due within the horizon are scored with the data known then,
    and the predictions are compared with what happened (Brier score against the base rate, and predicted vs actual
    breach counts). Entities get the expected number of breaches with an interval from the sum of Bernoulli variances."""
    df = _frame(ctx, input).copy()
    for c in ("detected_at", "sla_due_at", "remediated_at"):
        df[c] = pd.to_datetime(df[c], utc=True, errors="coerce")
    as_of = pd.Timestamp(ctx.as_of, tz="UTC") + pd.Timedelta(days=1)
    hz = pd.Timedelta(days=int(horizon_days))
    # backtest
    ref = as_of - pd.Timedelta(days=int(backtest_days))
    bt = df[(df["detected_at"] <= ref) & (df["remediated_at"].isna() | (df["remediated_at"] > ref))
            & (df["sla_due_at"] > ref) & (df["sla_due_at"] <= ref + hz) & (df["sla_due_at"] <= as_of)]
    meta: dict[str, Any] = {"kind": "probability", "horizon": f"next {horizon_days} days", "interval_level": interval,
                            "target_date": str((as_of - pd.Timedelta(days=1) + hz).date()), "method": f"Kaplan-Meier time-to-fix survival by {group}"}
    if len(bt) < int(min_backtest):
        ctx.values.update(prediction_validated=False, prediction_meta={**meta, "not_validated": [f"only {len(bt)} items to backtest, {min_backtest} needed"]})
        ctx.frames[output] = pd.DataFrame()
        ctx.calculations.append(f"SLA breach backtest: {len(bt)} items, fewer than {min_backtest}: no validated prediction")
        return {"validated": False, "backtest_items": int(len(bt))}
    p_bt = _breach_probs(df, bt, ref, group, int(min_group))
    actual = (bt["remediated_at"].isna() | (bt["remediated_at"] > bt["sla_due_at"])).astype(float).to_numpy()
    past = df[(df["sla_due_at"] <= ref)]
    base = float(((past["remediated_at"].isna()) | (past["remediated_at"] > past["sla_due_at"])).mean()) if len(past) else float(actual.mean())
    brier = float(np.mean((p_bt - actual) ** 2))
    brier_base = float(np.mean((base - actual) ** 2))
    skill = 1 - brier / brier_base if brier_base else 0.0
    validated = skill > 0
    meta["backtest"] = {"as_of": str((ref - pd.Timedelta(days=1)).date()), "items": int(len(bt)), "brier": round(brier, 4), "base_rate_brier": round(brier_base, 4),
                        "skill": round(skill, 3), "predicted_breaches": round(float(p_bt.sum()), 1), "actual_breaches": int(actual.sum()),
                        "passed": bool(validated), "quality": round(min(1.0, 0.5 + max(skill, 0.0)), 3)}
    ctx.calculations.append(f"SLA breach backtest at {meta['backtest']['as_of']}: {len(bt)} items due within {horizon_days} days; predicted "
                            f"{p_bt.sum():.1f} breaches, actual {int(actual.sum())}; Brier {brier:.3f} vs base rate {brier_base:.3f} "
                            f"(skill {skill:+.2f}) → {'validated' if validated else 'not validated'}")
    if not validated:
        ctx.values.update(prediction_validated=False, prediction_meta={**meta, "not_validated": ["the method did not beat the base rate in the backtest"]})
        ctx.frames[output] = pd.DataFrame()
        return {"validated": False, **meta["backtest"]}
    # score what is open now and due within the horizon
    now = df[df["remediated_at"].isna() & (df["sla_due_at"] > as_of - pd.Timedelta(days=1)) & (df["sla_due_at"] <= as_of + hz)].copy()
    now["breach_probability"] = _breach_probs(df, now, as_of, group, int(min_group)) if len(now) else []
    z = _z(interval)
    extra = [c for c in extra_columns or [] if c in now]
    rows = []
    for eid, part in now.groupby(entity_column):
        p = part["breach_probability"].to_numpy(dtype=float)
        mu, sd = float(p.sum()), float(math.sqrt(float((p * (1 - p)).sum())))
        rows.append({entity_column: eid, name_column: part[name_column].iloc[0], "due_in_horizon": int(len(part)),
                     "expected_breaches": round(mu, 2), "low": round(max(0.0, mu - z * sd), 2), "high": round(min(float(len(part)), mu + z * sd), 2),
                     "max_probability": round(float(p.max()), 3), "critical_due": int((part[group] == "critical").sum()) if group in part else 0,
                     **{c: part[c].iloc[0] for c in extra}})
    out = pd.DataFrame(rows).sort_values("expected_breaches", ascending=False) if rows else pd.DataFrame()
    ctx.frames[output] = out
    ctx.frames["scored_items"] = now
    ctx.values.update(prediction_validated=True, prediction_meta=meta, scored_items=int(len(now)))
    ctx.calculations.append(f"Scored {len(now)} open vulnerabilities due by {meta['target_date']}; expected breaches per {entity_column.replace('_id', '')} "
                            f"with {interval:.0%} intervals (normal approximation of a sum of independent Bernoulli outcomes)")
    return {"validated": True, "scored": int(len(now)), "entities": int(len(out))}


@analytic_function("throughput_forecast", "Projected remediation throughput and backlog clearance time per group, by bootstrap of recent weekly fixes, backtested", kind="stats")
def throughput_forecast(ctx: AnalysisContext, weekly_input: str = "weekly", backlog_input: str = "metrics", group_column: str = "team_id",
                        week_column: str = "week", value: str = "fixes", backlog_column: str = "open_now", window_weeks: int = 26,
                        horizon_weeks: int = 13, sims: int = 2000, seed: int = 7, interval: float = 0.8, min_coverage: float = 0.6,
                        max_weeks: int = 104, output: str = "metrics", **_):
    """Weekly fixes over the last `window_weeks` are resampled (bootstrap) to simulate the next `horizon_weeks` and the
    time to clear today's open backlog at the current pace (ignoring new inflow, so it is a lower bound). Backtest:
    the same simulation from `horizon_weeks` ago is compared with the fixes that actually happened; the method is
    validated when its interval held the actual count for at least `min_coverage` of the groups."""
    weekly = _frame(ctx, weekly_input).copy()
    backlog = _frame(ctx, backlog_input).copy()
    weekly[week_column] = pd.to_datetime(weekly[week_column])
    rng = np.random.default_rng(int(seed))
    lo_q, hi_q = (1 - interval) / 2, 1 - (1 - interval) / 2
    hits, n_bt, errs, rows = 0, 0, [], []
    for g, part in weekly.groupby(group_column):
        series = part.sort_values(week_column)[value].astype(float).to_numpy()
        if len(series) < window_weeks + horizon_weeks:
            continue
        past = series[-(window_weeks + horizon_weeks):-horizon_weeks]
        actual = float(series[-horizon_weeks:].sum())
        sim = rng.choice(past, size=(int(sims), int(horizon_weeks)), replace=True).sum(axis=1)
        lo, hi = np.quantile(sim, [lo_q, hi_q])
        n_bt += 1
        hits += int(lo <= actual <= hi)
        errs.append(abs(float(np.median(sim)) - actual) / max(actual, 1.0))
    coverage = hits / n_bt if n_bt else 0.0
    validated = n_bt >= 3 and coverage >= float(min_coverage)
    meta = {"kind": "forecast", "method": f"bootstrap of weekly fixes over the last {window_weeks} weeks ({sims} simulations)",
            "horizon": f"next {horizon_weeks} weeks", "interval_level": interval,
            "target_date": str(ctx.as_of + timedelta(weeks=int(horizon_weeks))),
            "backtest": {"groups": n_bt, "interval_coverage": round(coverage, 2), "median_error": round(float(np.median(errs)), 3) if errs else None,
                         "weeks": horizon_weeks, "passed": bool(validated),
                         "quality": round(coverage * 0.6 + max(0.0, 1 - float(np.median(errs))) * 0.4, 3) if errs else 0.0}}
    ctx.calculations.append(f"Throughput backtest {horizon_weeks} weeks back over {n_bt} groups: the {interval:.0%} interval held the actual fixes for "
                            f"{coverage:.0%} (needed {min_coverage:.0%}); median error {meta['backtest']['median_error']} → {'validated' if validated else 'not validated'}")
    if not validated:
        ctx.values.update(prediction_validated=False, prediction_meta={**meta, "not_validated": [f"interval coverage {coverage:.0%} in the backtest, {min_coverage:.0%} needed"]})
        ctx.frames[output] = backlog.iloc[0:0]
        return {"validated": False, **meta["backtest"]}
    for _, b in backlog.iterrows():
        part = weekly[weekly[group_column].astype(str) == str(b[group_column])].sort_values(week_column)
        recent = part[value].astype(float).to_numpy()[-window_weeks:]
        if not len(recent):
            continue
        sim = rng.choice(recent, size=(int(sims), int(max_weeks)), replace=True)
        cum = sim.cumsum(axis=1)
        need = float(b[backlog_column] or 0)
        weeks = np.where(cum[:, -1] >= need, (cum >= need).argmax(axis=1) + 1, max_weeks) if need > 0 else np.zeros(int(sims))
        nxt = cum[:, int(horizon_weeks) - 1]
        rows.append({**b.to_dict(), "weekly_rate": round(float(recent.mean()), 2), "clearance_weeks": float(np.median(weeks)),
                     "clearance_low": float(np.quantile(weeks, lo_q)), "clearance_high": float(np.quantile(weeks, hi_q)),
                     "fixes_next": float(np.median(nxt)), "fixes_low": float(np.quantile(nxt, lo_q)), "fixes_high": float(np.quantile(nxt, hi_q))})
    out = pd.DataFrame(rows)
    ctx.frames[output] = out
    ctx.values.update(prediction_validated=True, prediction_meta=meta)
    ctx.calculations.append(f"Clearance time = weeks until simulated cumulative fixes reach today's open backlog (median and {interval:.0%} interval); "
                            "new inflow is not added, so real clearance will take at least this long")
    return {"validated": True, "groups": int(len(out))}


def _prediction_items(df: pd.DataFrame, p: dict[str, Any]) -> list[dict[str, Any]]:
    cols = p.get("prediction_columns") or {}
    est, lo, hi, cur = cols.get("estimate", "forecast"), cols.get("low", "low"), cols.get("high", "high"), cols.get("current", "current")
    idc, namec = p.get("id_column"), p.get("name_column") or p.get("id_column")
    out = []
    for r in _records(df.head(int(p.get("top_n", 5)))):
        out.append({"id": str(r.get(idc)) if idc else None, "name": str(r.get(namec)) if namec else None, "estimate": r.get(est),
                    "low": r.get(lo), "high": r.get(hi), "current": r.get(cur), "unit": cols.get("unit", "")})
    return out


@analytic_function("predictive_signal", "Signal for a validated prediction: estimate, interval, horizon, method and backtest", kind="output")
def predictive_signal(ctx: AnalysisContext, input: str = "flagged", **kw):
    meta = ctx.values.get("prediction_meta") or {}
    if not ctx.values.get("prediction_validated"):
        ctx.stopped = ctx.stopped or ("No validated prediction: " + "; ".join(meta.get("not_validated") or ["the backtest did not pass"]))
        return {"signals": 0}
    n0 = len(ctx.signals)
    res = build_signal(ctx, input=input, **kw)
    if len(ctx.signals) == n0:
        return res
    s = ctx.signals[-1]
    p = ctx.params
    level = meta.get("interval_level", 0.8)
    s["prediction"] = {**{k: v for k, v in meta.items() if k != "not_validated"}, "validated": True,
                       "items": _prediction_items(ctx.frames.get(input, pd.DataFrame()), p),
                       "estimate_label": (p.get("prediction_columns") or {}).get("label", "Forecast"),
                       "not_validated": meta.get("not_validated") or [],
                       "uncertainty": f"{level:.0%} interval: the actual value is expected to fall inside it about {round(level * 10)} times in 10. "
                                      "It assumes recent patterns continue; a change in process, staffing or scanning breaks that assumption."}
    _confidence(s, (meta.get("backtest") or {}).get("quality", 0.0), "backtest")
    return res


def _confidence(s: dict[str, Any], quality: float, basis: str) -> None:
    """Confidence of a predictive or prescriptive signal: how well its method held on past data (the backtest) or how
    complete its inputs are, with the data completeness of the evidence. Never above 0.95."""
    completeness = float((s.get("scores") or {}).get("data_completeness", 1.0))
    conf = round(min(0.95, 0.7 * float(quality) + 0.3 * completeness), 3)
    s["confidence"] = conf
    s["confidence_label"] = "high" if conf >= 0.7 else ("medium" if conf >= 0.45 else "low")
    s.setdefault("scores", {})["confidence"] = conf
    s["confidence_basis"] = basis
    s["classification"] = "confirmed" if conf >= 0.6 and completeness >= 0.8 else "potential"


# =============================================================================== prescriptive
def _why(row: dict[str, Any], factors: list[dict[str, Any]]) -> list[str]:
    out = []
    for f in factors:
        try:
            if f.get("when") and not evaluate(f["when"], row):
                continue
            out.append(render(f["label"], row))
        except Exception:
            continue
    return out


@analytic_function("prioritize", "Rank items by a transparent risk score; each keeps the factors behind its rank and the constraints that apply", kind="python")
def prioritize(ctx: AnalysisContext, input: str = "metrics", score: str = "risk_score", factors: list[dict[str, Any]] | None = None,
               constraints: list[dict[str, Any]] | None = None, exclude: str | None = None, top_n: int = 10, output: str = "flagged",
               id_column: str | None = None, **_):
    """`score` is an expression over each row (e.g. ``cvss_score * crit_weight * exposure``). `factors` explain the score
    ({label, when}); `constraints` are conditions that limit an action ({label, when}); `exclude` removes rows that must
    not be recommended (e.g. accepted risks)."""
    df = _frame(ctx, input).copy()
    if exclude and len(df):
        keep = [not bool(evaluate(exclude, r)) for r in df.to_dict(orient="records")]
        dropped = len(df) - sum(keep)
        df = df[pd.Series(keep, index=df.index, dtype=bool)]
        ctx.calculations.append(f"Excluded {dropped} item(s) that must not be recommended ({exclude})")
    if ctx.scope_ids and id_column and id_column in df:
        df = df[df[id_column].astype(str).isin([str(x) for x in ctx.scope_ids])]
    if df.empty:
        ctx.frames[output] = df
        ctx.values.update(flagged_count=0, population_size=0)
        return {"ranked": 0}
    rows = df.to_dict(orient="records")
    df["priority_score"] = [round(float(evaluate(score, r) or 0.0), 4) for r in rows]
    df = df.sort_values("priority_score", ascending=False)
    total = float(df["priority_score"].sum()) or 1.0
    df["share_of_risk"] = (df["priority_score"] / total).round(4)
    df["cumulative_share"] = df["share_of_risk"].cumsum().round(4)
    df["rank"] = range(1, len(df) + 1)
    recs = df.to_dict(orient="records")
    df["why"] = ["; ".join(_why(r, factors or [])) for r in recs]
    df["constraints"] = ["; ".join(_why(r, constraints or [])) for r in recs]
    top = df.head(int(top_n))
    ctx.frames[output] = top
    ctx.frames[f"{output}_top"] = top
    ctx.frames["ranked"] = df
    ctx.values.update(flagged_count=int(len(top)), population_size=int(len(df)), covered_share=float(top["share_of_risk"].sum()))
    if id_column and id_column in top:
        ctx.values["flagged_ids"] = [str(x) for x in top[id_column]]
    ctx.calculations.append(f"Priority score = {score}; top {len(top)} of {len(df)} items hold {top['share_of_risk'].sum():.0%} of the total score")
    return {"ranked": int(len(df)), "top": int(len(top)), "covered_share": round(float(top["share_of_risk"].sum()), 3)}


@analytic_function("sequence_actions", "Group items into remediation actions (one per component, server…), order them by risk removed per action", kind="python")
def sequence_actions(ctx: AnalysisContext, input: str = "metrics", action_column: str = "component", score: str = "risk_score",
                     count_label: str = "vulnerabilities", aggregates: dict[str, str] | None = None, factors: list[dict[str, Any]] | None = None,
                     constraints: list[dict[str, Any]] | None = None, exclude: str | None = None, top_n: int = 8, output: str = "flagged", **_):
    """Each action (e.g. upgrading one component, or one maintenance window on one server) clears every item that
    shares the action key. Actions are ordered by the risk they remove; the cumulative share shows how much of the
    total open risk the first N actions remove. `aggregates` adds per-action columns: {name: "sum|max|nunique:column"}."""
    df = _frame(ctx, input).copy()
    if exclude and len(df):
        df = df[pd.Series([not bool(evaluate(exclude, r)) for r in df.to_dict(orient="records")], index=df.index, dtype=bool)]
    if df.empty or action_column not in df:
        ctx.frames[output] = pd.DataFrame()
        ctx.values.update(flagged_count=0, population_size=0)
        return {"actions": 0}
    df["_score"] = [float(evaluate(score, r) or 0.0) for r in df.to_dict(orient="records")]
    g = df.groupby(action_column)
    out = pd.DataFrame({"items": g.size(), "risk_removed": g["_score"].sum().round(2)})
    for name, spec in (aggregates or {}).items():
        fn, col = spec.split(":", 1)
        if col in df:
            out[name] = getattr(g[col], fn)() if fn != "nunique" else g[col].nunique()
    out = out.reset_index().sort_values(["risk_removed", "items"], ascending=False)
    total = float(df["_score"].sum()) or 1.0
    out["share_of_risk"] = (out["risk_removed"] / total).round(4)
    out["cumulative_share"] = out["share_of_risk"].cumsum().round(4)
    out["step"] = range(1, len(out) + 1)
    recs = out.to_dict(orient="records")
    out["why"] = ["; ".join(_why(r, factors or [])) for r in recs]
    out["constraints"] = ["; ".join(_why(r, constraints or [])) for r in recs]
    top = out.head(int(top_n))
    ctx.frames[output] = top
    ctx.frames[f"{output}_top"] = top
    ctx.values.update(flagged_count=int(len(top)), population_size=int(len(out)), covered_share=float(top["share_of_risk"].sum()),
                      flagged_ids=[str(x) for x in top[action_column]])
    ctx.calculations.append(f"{len(out)} actions (one per {action_column.replace('_', ' ')}) clear {len(df)} {count_label}; the first {len(top)} remove "
                            f"{top['share_of_risk'].sum():.0%} of the open risk score ({score})")
    return {"actions": int(len(out)), "top": int(len(top)), "covered_share": round(float(top["share_of_risk"].sum()), 3)}


@analytic_function("capacity_allocation", "Teams that cannot clear overdue risk at their current pace, the extra fixes per week they need, and teams with spare pace", kind="python")
def capacity_allocation(ctx: AnalysisContext, input: str = "metrics", id_column: str = "team_id", name_column: str = "name",
                        rate_column: str = "weekly_rate", inflow_column: str = "weekly_inflow", overdue_column: str = "overdue_now",
                        risk_column: str = "open_risk", target_weeks: int = 13, min_gap: float = 0.5, top_n: int = 5, output: str = "flagged", **_):
    """Required pace = new findings per week + overdue findings / `target_weeks`. Gap = required − current pace.
    Teams with a gap of at least `min_gap` fixes per week need capacity; teams whose pace exceeds their own required
    pace have spare pace that could be lent. Recipients are ordered by open risk, and each gets the donors whose spare
    pace covers its gap first."""
    df = _frame(ctx, input).copy()
    for c in (rate_column, inflow_column, overdue_column, risk_column):
        df[c] = pd.to_numeric(df.get(c, 0), errors="coerce").fillna(0.0)
    df["required_rate"] = (df[inflow_column] + df[overdue_column] / float(target_weeks)).round(2)
    df["gap"] = (df["required_rate"] - df[rate_column]).round(2)
    donors = df[df["gap"] < 0].assign(spare=lambda x: (-x["gap"]).round(2)).sort_values("spare", ascending=False)
    need = df[df["gap"] >= float(min_gap)].sort_values(risk_column, ascending=False).copy()
    spare = {r[id_column]: r["spare"] for r in donors.to_dict(orient="records")}
    names = {r[id_column]: r[name_column] for r in df.to_dict(orient="records")}
    sources, covered = [], []
    for r in need.to_dict(orient="records"):
        left, got = float(r["gap"]), []
        for d in list(spare):
            if left <= 0:
                break
            take = round(min(spare[d], left), 2)
            if take <= 0:
                continue
            got.append(f"{names[d]} ({take:g}/week)")
            spare[d] = round(spare[d] - take, 2)
            left = round(left - take, 2)
        sources.append(", ".join(got) or "new capacity (no team fixes faster than it needs to)")
        covered.append(round(float(r["gap"]) - max(left, 0.0), 2))
    need["suggested_sources"] = sources
    need["gap_covered"] = covered
    need["why"] = [f"{int(r[overdue_column])} overdue and {r[inflow_column]:.1f} new per week need {r['required_rate']:.1f} fixes per week to clear the "
                   f"overdue backlog in {target_weeks} weeks; the team fixes {r[rate_column]:.1f} per week" for r in need.to_dict(orient="records")]
    need["constraints"] = "Moving capacity assumes the people can work on this team's platforms; confirm skills and access before reallocating"
    top = need.head(int(top_n))
    ctx.frames[output] = top
    ctx.frames[f"{output}_top"] = top
    ctx.frames["donors"] = donors
    ctx.values.update(flagged_count=int(len(top)), population_size=int(len(df)), flagged_ids=[str(x) for x in top[id_column]],
                      spare_total=float(donors["spare"].sum()) if len(donors) else 0.0, gap_total=float(need["gap"].sum()) if len(need) else 0.0)
    ctx.calculations.append(f"Required pace = {inflow_column} + {overdue_column} / {target_weeks}; gap = required − {rate_column}. "
                            f"{len(need)} team(s) short by {ctx.values['gap_total']:.1f} fixes/week in total; {len(donors)} team(s) with "
                            f"{ctx.values['spare_total']:.1f} fixes/week to spare")
    return {"need": int(len(need)), "donors": int(len(donors))}


@analytic_function("prescriptive_signal", "Signal for ranked recommendations: each action with why, evidence, constraints and expected impact", kind="output")
def prescriptive_signal(ctx: AnalysisContext, input: str = "flagged", action: str = "", target: str | None = None,
                        evidence_columns: list[str] | None = None, impact: str | None = None, basis: str = "", constraints: list[str] | None = None,
                        expected_impact: str | None = None, **kw):
    n0 = len(ctx.signals)
    res = build_signal(ctx, input=input, **kw)
    if len(ctx.signals) == n0:
        return res
    s = ctx.signals[-1]
    p = ctx.params
    df = ctx.frames.get(input, pd.DataFrame())
    target = target or p.get("name_column") or p.get("id_column")
    actions = []
    for r in _records(df.head(int(p.get("top_n", 5)))):
        names = {**r, "top": r}
        actions.append({"rank": r.get("rank") or r.get("step") or len(actions) + 1, "target": str(r.get(target)) if target else None,
                        "action": render(action, names) if action else s.get("recommended_action"),
                        "why": r.get("why") or "", "constraints": r.get("constraints") or "",
                        "evidence": {c: r.get(c) for c in (evidence_columns or []) if c in r},
                        "impact": render(impact, names) if impact else None})
    if expected_impact:
        totals = {f"sum_{c}": float(pd.to_numeric(df[c], errors="coerce").sum()) for c in df.columns if pd.api.types.is_numeric_dtype(df[c])}
        expected_impact = render(expected_impact, {**ctx.values, **totals, "count": len(actions)})
    elif ctx.values.get("covered_share") is not None:
        expected_impact = f"The first {len(actions)} action(s) address {ctx.values['covered_share']:.0%} of the open risk score."
    s["recommendation"] = {"actions": actions, "basis": basis or ctx.capability.get("methodology", ""),
                           "expected_impact": expected_impact,
                           "constraints": constraints or [], "validated_on": "current data; re-run after the actions to confirm the reduction"}
    rows = int(ctx.values.get("population_size") or 0)
    _confidence(s, 0.9 if rows >= 10 else 0.6, "completeness of the ranking inputs")
    return res
