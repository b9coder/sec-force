"""Application risk model: query-backed metrics, pandas scoring and the views built on them.

Two lenses rank the whole application estate:

* ``risk``: overall security concern (critical exposure, aged and overdue backlog, open findings,
  linked incidents, recurrence, business criticality and internet exposure).
* ``remediation``: applications that are not getting remediated (aged and overdue backlog, SLA breaches,
  low remediation rate, slow fixes, recurrence and a growing backlog).

Each factor is normalised against the estate (value / enterprise 90th percentile, capped at 1; rates are used
as they are), weighted, and summed to a 0-100 score. The weighted terms are the score's *drivers*, which is
how every view explains why an application ranks where it does.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from secforce_shared.data_access.sql_validator import SQLValidationError
from secforce_agent.playbooks.engine import get_as_of

SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
CRITICALITY = {"critical": 1.0, "high": 0.75, "medium": 0.5, "low": 0.25}


@dataclass(frozen=True)
class Factor:
    key: str
    label: str
    fmt: str  # int | pct | days | score
    describe: str  # sentence template; {v} value, {m} enterprise median
    kind: str = "count"  # count (normalise by p90) | rate (0-1 as is) | inverse_rate (1 - rate) | exposure (0-1)
    short: str = ""  # compact column header


FACTORS: dict[str, Factor] = {f.key: f for f in [
    Factor("open_critical", "Open critical vulnerabilities", "int", "{v} open critical vulnerabilities (enterprise median {m})", short="Critical"),
    Factor("open_high", "Open high vulnerabilities", "int", "{v} open high vulnerabilities (enterprise median {m})", short="Open high"),
    Factor("aged_90", "Critical/high open > 90 days", "int", "{v} critical/high vulnerabilities open for more than 90 days (median {m})", short="Aged"),
    Factor("overdue", "Past SLA (open)", "int", "{v} open vulnerabilities past their SLA due date (median {m})", short="Past SLA"),
    Factor("sla_breach_rate", "SLA breach rate (180 days)", "pct", "{v} of vulnerabilities found in the last 180 days breached SLA (median {m})", "rate", short="SLA breach"),
    Factor("remediation_rate", "Remediation rate (180 days)", "pct", "only {v} of vulnerabilities found in the last 180 days are remediated (median {m})", "inverse_rate", short="Fix rate"),
    Factor("mttr_days", "Median days to remediate", "days", "median {v} to remediate (enterprise median {m})", short="Days to fix"),
    Factor("recurring", "Recurring vulnerabilities (365 days)", "int", "{v} vulnerabilities recurred in the last year (median {m})", short="Recurring"),
    Factor("backlog_growth", "Backlog change (90 days)", "int", "open backlog grew by {v} in 90 days (median {m})", short="Backlog Δ 90d"),
    Factor("open_findings", "Open critical/high security findings", "int",
           "{v} open critical/high security findings from scans and tests, separate from vulnerabilities (median {m})", short="Findings"),
    Factor("incidents_90", "Linked incidents (90 days)", "int", "{v} security incidents on its servers in the last 90 days (median {m})", short="Incidents"),
    Factor("exposure", "Business exposure", "score", "{v} business exposure from criticality and internet exposure", "exposure", short="Exposure"),
]}

LENSES: dict[str, dict[str, Any]] = {
    "risk": {
        "label": "Security concern",
        "description": "Overall security concern: critical exposure, aged and overdue backlog, open findings, linked incidents, "
                       "recurrence, business criticality and internet exposure.",
        "weights": {"open_critical": 0.20, "open_high": 0.06, "aged_90": 0.12, "overdue": 0.12, "open_findings": 0.10,
                    "incidents_90": 0.12, "recurring": 0.06, "sla_breach_rate": 0.08, "exposure": 0.14},
        "columns": ["open_critical", "aged_90", "overdue", "incidents_90"],
        # factor groups for charts (few enough colours to read)
        "groups": {"Critical/high exposure": ["open_critical", "open_high"], "Aged and overdue": ["aged_90", "overdue"],
                   "SLA and recurrence": ["sla_breach_rate", "recurring"], "Findings and incidents": ["open_findings", "incidents_90"],
                   "Business exposure": ["exposure"]},
    },
    "remediation": {
        "label": "Not getting remediated",
        "description": "Remediation failure: aged and overdue backlog, SLA breaches, low remediation rate, slow fixes, recurrence "
                       "and a growing backlog.",
        "weights": {"aged_90": 0.22, "overdue": 0.20, "sla_breach_rate": 0.16, "remediation_rate": 0.14, "mttr_days": 0.10,
                    "recurring": 0.10, "backlog_growth": 0.08},
        "columns": ["aged_90", "overdue", "sla_breach_rate", "mttr_days"],
        "groups": {"Aged backlog": ["aged_90"], "Overdue": ["overdue"], "SLA breaches": ["sla_breach_rate"],
                   "Slow or low remediation": ["remediation_rate", "mttr_days"], "Recurrence and growth": ["recurring", "backlog_growth"]},
    },
}

Q_APPS = """SELECT ap.application_id, ap.name, ap.business_unit, ap.criticality, ap.environment, ap.internet_facing,
       ow.name AS owner_name, tm.name AS team_name
FROM secdata.applications ap
LEFT JOIN secdata.app_owners ow ON ow.owner_id = ap.owner_id
LEFT JOIN secdata.teams tm ON tm.team_id = ap.team_id"""
Q_VULNS = """SELECT vu.vulnerability_id, vu.application_id, vu.server_id, vu.cve_id, vu.title, vu.category, vu.severity, vu.cvss_score,
       vu.status, vu.detected_at, vu.sla_due_at, vu.remediated_at, vu.is_recurrence
FROM secdata.vulnerabilities vu"""
Q_FINDINGS = """SELECT sf.finding_id, sf.application_id, sf.source, sf.severity, sf.title, sf.status, sf.found_at, sf.closed_at
FROM secdata.security_findings sf"""
Q_INCIDENTS = """SELECT aps.application_id, si.incident_id, si.title, si.category, si.severity, si.status, si.occurred_at, ast.hostname
FROM secdata.application_servers aps
JOIN secdata.assets ast ON ast.server_id = aps.server_id
JOIN secdata.incident_assets ia ON ia.asset_id = ast.asset_id
JOIN secdata.security_incidents si ON si.incident_id = ia.incident_id
WHERE si.occurred_at >= :since"""
Q_SERVERS = """SELECT aps.application_id, sv.server_id, sv.hostname, sv.environment, sv.datacenter, sv.criticality
FROM secdata.application_servers aps JOIN secdata.servers sv ON sv.server_id = aps.server_id
WHERE aps.application_id = ANY(:ids)"""
Q_THIRD_PARTIES = """SELECT asv.application_id, bs.name AS service_name, vd.vendor_id, vd.name AS vendor_name, vd.risk_rating, vd.current_risk_score,
       vs.dependency_level
FROM secdata.application_services asv
JOIN secdata.business_services bs ON bs.service_id = asv.service_id
JOIN secdata.vendor_services vs ON vs.service_id = asv.service_id
JOIN secdata.vendors vd ON vd.vendor_id = vs.vendor_id
WHERE asv.application_id = ANY(:ids)"""
Q_EXCEPTIONS = """SELECT rx.exception_id, rx.application_id, rx.vulnerability_id, rx.reason, rx.status, rx.expires_at
FROM secdata.risk_exceptions rx WHERE rx.application_id = ANY(:ids)"""


OTHER_DOMAIN_FACTORS = {"incidents_90"}  # factors that read another domain's data (Security Operations)


def _without(lens: dict[str, Any], drop: set[str]) -> dict[str, Any]:
    """The lens without `drop`, its remaining weights scaled back to the same total."""
    w = {k: v for k, v in lens["weights"].items() if k not in drop}
    total, kept = sum(lens["weights"].values()), sum(w.values()) or 1.0
    return {**lens, "weights": {k: round(v * total / kept, 4) for k, v in w.items()},
            "columns": [c for c in lens["columns"] if c not in drop],
            "groups": {g: [k for k in ks if k not in drop] for g, ks in lens["groups"].items() if [k for k in ks if k not in drop]},
            "description": lens["description"].replace("open findings, linked incidents,", "open findings,")}


def _frame(res) -> pd.DataFrame:
    return pd.DataFrame(res.rows, columns=res.columns)


def _ts(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, utc=True, errors="coerce")


class ApplicationRiskModel:
    """Loads the estate once per request and computes metrics, scores, drivers and views."""

    entity_type = "application"

    def __init__(self, executor, cross_domain: bool = True, exclude_backlog: set[str] | None = None) -> None:
        """`cross_domain=False` keeps the model inside Vulnerability Management: incidents (SOC) and third parties (TPRM) are
        neither queried nor scored, and the risk lens is re-weighted over the remaining factors.

        `exclude_backlog`: vulnerability ids that a published security-context policy excludes from overdue and aged counts
        (valid risk acceptances). Their severity is still counted."""
        self.ex = executor
        self.exclude_backlog = set(exclude_backlog or ())
        self.cross_domain = cross_domain
        self.lenses = LENSES if cross_domain else {k: _without(v, OTHER_DOMAIN_FACTORS) for k, v in LENSES.items()}
        self.factor_keys = [k for k in FACTORS if cross_domain or k not in OTHER_DOMAIN_FACTORS]
        self.as_of: date = get_as_of(executor)
        self.now = pd.Timestamp(self.as_of, tz="UTC") + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        self.steps: list[dict[str, Any]] = []
        self.apps = _frame(executor.run(Q_APPS, {}, purpose="Load the application estate", max_rows=5000))
        self.vulns = _frame(executor.run(Q_VULNS, {}, purpose="Load vulnerabilities for every application", max_rows=20000))
        self.findings = _frame(executor.run(Q_FINDINGS, {}, purpose="Load security findings", max_rows=20000))
        self.incidents = (_frame(executor.run(Q_INCIDENTS, {"since": self.as_of - timedelta(days=365)},
                                              purpose="Link security incidents to applications through servers and assets", max_rows=20000))
                          if cross_domain else pd.DataFrame(columns=["application_id", "incident_id", "title", "category", "severity", "status",
                                                                     "occurred_at", "hostname"]))
        for df, cols in ((self.vulns, ["detected_at", "sla_due_at", "remediated_at"]), (self.findings, ["found_at", "closed_at"]),
                         (self.incidents, ["occurred_at"])):
            for c in cols:
                df[c] = _ts(df[c])
        self.metrics = self._metrics()
        self._step("python", "Compute per-application metrics",
                   f"{len(self.apps)} applications, {len(self.vulns)} vulnerabilities, {len(self.findings)} findings and "
                   + (f"{self.incidents['incident_id'].nunique() if len(self.incidents) else 0} linked incidents" if cross_domain
                      else "no data from other domains") + f" analysed with pandas (as of {self.as_of}).")

    # ------------------------------------------------------------------ metrics
    def _step(self, kind: str, name: str, detail: str) -> None:
        self.steps.append({"type": kind, "name": name, "detail": detail})

    def _metrics(self) -> pd.DataFrame:
        v, now = self.vulns.copy(), self.now
        d90, d180, d365 = now - pd.Timedelta(days=90), now - pd.Timedelta(days=180), now - pd.Timedelta(days=365)
        is_open = v["status"].eq("open")
        crit_high = v["severity"].isin(["critical", "high"])
        v["age_days"] = (now - v["detected_at"]).dt.days
        v["is_open"] = is_open
        v["open_critical"] = is_open & v["severity"].eq("critical")
        v["open_high"] = is_open & v["severity"].eq("high")
        accepted = v["vulnerability_id"].astype(str).isin(self.exclude_backlog)
        v["aged_90"] = is_open & crit_high & (v["age_days"] > 90) & ~accepted
        v["overdue"] = is_open & v["sla_due_at"].notna() & (v["sla_due_at"] < now) & ~accepted
        recent = v["detected_at"] >= d180
        v["recent"] = recent
        breached = (v["remediated_at"].notna() & (v["remediated_at"] > v["sla_due_at"])) | (is_open & (v["sla_due_at"] < now))
        v["recent_breached"] = recent & breached
        v["recent_remediated"] = recent & v["status"].eq("remediated")
        v["recurring"] = v["is_recurrence"].fillna(False).astype(bool) & (v["detected_at"] >= d365)
        fixed_recent = v["remediated_at"].notna() & (v["remediated_at"] >= d180)
        v["fix_days"] = np.where(fixed_recent, (v["remediated_at"] - v["detected_at"]).dt.days, np.nan)
        open_then = (v["detected_at"] <= d90) & (v["remediated_at"].isna() | (v["remediated_at"] > d90)) & ~v["status"].eq("risk_accepted")
        v["open_90_ago"] = open_then
        self.vulns = v
        g = v.groupby("application_id")
        m = pd.DataFrame({
            "open_vulns": g["is_open"].sum(), "open_critical": g["open_critical"].sum(), "open_high": g["open_high"].sum(),
            "aged_90": g["aged_90"].sum(), "overdue": g["overdue"].sum(), "recent": g["recent"].sum(),
            "recent_breached": g["recent_breached"].sum(), "recent_remediated": g["recent_remediated"].sum(),
            "recurring": g["recurring"].sum(), "mttr_days": g["fix_days"].median(), "open_90_ago": g["open_90_ago"].sum(),
            "oldest_open_days": v[v["is_open"]].groupby("application_id")["age_days"].max(),
        })
        m = self.apps.set_index("application_id").join(m, how="left")
        for c in ("open_vulns", "open_critical", "open_high", "aged_90", "overdue", "recent", "recent_breached", "recent_remediated",
                  "recurring", "open_90_ago"):
            m[c] = m[c].fillna(0).astype(int)
        enough = m["recent"] >= 3
        m["sla_breach_rate"] = np.where(enough, m["recent_breached"] / m["recent"].clip(lower=1), np.nan)
        m["remediation_rate"] = np.where(enough, m["recent_remediated"] / m["recent"].clip(lower=1), np.nan)
        m["backlog_growth"] = (m["open_vulns"] - m["open_90_ago"]).astype(int)
        f = self.findings
        if len(f):
            of = f[f["status"].eq("open") & f["severity"].isin(["critical", "high"])].groupby("application_id").size()
            m["open_findings"] = of.reindex(m.index).fillna(0).astype(int)
        else:
            m["open_findings"] = 0
        inc = self.incidents
        if len(inc):
            i90 = inc[inc["occurred_at"] >= d90].groupby("application_id")["incident_id"].nunique()
            m["incidents_90"] = i90.reindex(m.index).fillna(0).astype(int)
        else:
            m["incidents_90"] = 0
        crit = m["criticality"].map(CRITICALITY).fillna(0.5)
        m["exposure"] = (0.7 * crit + 0.3 * m["internet_facing"].fillna(False).astype(float)).round(3)
        return m

    # ------------------------------------------------------------------ drillable figures
    FIGURE_FLAGS = {"open_critical": "open_critical", "open_high": "open_high", "aged_90": "aged_90", "overdue": "overdue",
                    "sla_breach_rate": "recent_breached", "remediation_rate": "recent_remediated", "recurring": "recurring"}

    def figure(self, app_id: str, factor: str, value: Any) -> dict[str, Any] | None:
        """The records behind one of this application's numbers (see agents/drill.py): their count and ids."""
        from secforce_agent.agents import drill

        name = str(self.metrics.loc[app_id, "name"])
        if factor in self.FIGURE_FLAGS:
            v = self.vulns[(self.vulns["application_id"] == app_id) & self.vulns[self.FIGURE_FLAGS[factor]].astype(bool)]
        elif factor == "mttr_days":
            v = self.vulns[(self.vulns["application_id"] == app_id) & self.vulns["fix_days"].notna()]
        elif factor == "open_findings":
            f = self.findings
            if not len(f):
                return None
            sel = f[(f["application_id"] == app_id) & f["status"].eq("open") & f["severity"].isin(["critical", "high"])]
            return drill.application_figure(factor, app_id, name, value, len(sel), sel["finding_id"].astype(str).tolist())
        else:
            return None
        excluded = sorted(set(self.vulns.loc[self.vulns["application_id"] == app_id, "vulnerability_id"].astype(str)) & self.exclude_backlog)
        return drill.application_figure(factor, app_id, name, value, len(v), v["vulnerability_id"].astype(str).tolist(), excluded)

    def medians(self) -> dict[str, float | None]:
        out = {}
        for k in self.factor_keys:
            s = self.metrics[k].dropna()
            out[k] = float(s.median()) if len(s) else None
        return out

    def scores(self, lens: str) -> pd.DataFrame:
        """Weighted, normalised factor terms per application (each 0-100 * weight) and the total score."""
        cfg = self.lenses[lens]
        m = self.metrics
        terms = pd.DataFrame(index=m.index)
        for k, w in cfg["weights"].items():
            f = FACTORS[k]
            col = m[k].astype(float)
            if f.kind == "rate":
                norm = col.fillna(col.median())
            elif f.kind == "inverse_rate":
                norm = 1 - col.fillna(col.median())
            elif f.kind == "exposure":
                norm = col
            else:
                pos = col.clip(lower=0)
                p90 = float(pos.quantile(0.9)) or float(pos.max()) or 1.0
                norm = (pos / p90).clip(upper=1).fillna(0)
            terms[k] = (norm.clip(0, 1) * w * 100).round(2)
        terms["score"] = terms.sum(axis=1).round(1)
        return terms

    # ------------------------------------------------------------------ formatting helpers
    @staticmethod
    def fmt(key: str, v: Any) -> str:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "n/a"
        f = FACTORS[key].fmt if key in FACTORS else "int"
        if f == "pct":
            return f"{float(v):.0%}"
        if f == "days":
            return f"{float(v):.0f} days"
        if f == "score":
            return f"{float(v):.2f}"
        return f"{int(round(float(v)))}"

    def _drivers(self, app_id: str, terms: pd.DataFrame, lens: str, medians: dict[str, Any], n: int = 3) -> list[dict[str, Any]]:
        row, m = terms.loc[app_id], self.metrics.loc[app_id]
        out = []
        for k in sorted(self.lenses[lens]["weights"], key=lambda k: -row[k]):
            if row[k] <= 0:
                continue
            f, val = FACTORS[k], m[k]
            text = _singular(f.describe.format(v=self.fmt(k, val), m=self.fmt(k, medians.get(k))), val if f.fmt == "int" else None)
            if k == "exposure":
                text = f"{m['criticality']} business criticality" + (", internet-facing" if bool(m["internet_facing"]) else ", internal only")
            out.append({"factor": k, "label": f.label, "value": _num(val), "median": _num(medians.get(k)), "contribution": float(row[k]),
                        "text": text})
            if len(out) >= n:
                break
        return out

    def _identity(self, app_id: str) -> dict[str, Any]:
        m = self.metrics.loc[app_id]
        return {"id": app_id, "name": m["name"], "business_unit": m["business_unit"], "criticality": m["criticality"],
                "environment": m["environment"], "internet_facing": bool(m["internet_facing"]), "owner": m["owner_name"], "team": m["team_name"]}

    def excluded(self, view: str = "profile", lens: str | None = None) -> list[dict[str, str]]:
        """What a single-domain (Vulnerability Management) view leaves out, so the user can ask for it."""
        if self.cross_domain:
            return []
        out = []
        if view != "rank" or OTHER_DOMAIN_FACTORS & set(LENSES[lens or "risk"]["weights"]):
            out.append({"domain": "soc", "what": "linked security incidents"})
        if view == "profile":
            out.append({"domain": "third_party", "what": "third parties supporting the application"})
        return out

    def names(self) -> dict[str, str]:
        return dict(zip(self.apps["application_id"], self.apps["name"]))

    # ------------------------------------------------------------------ views
    def rank(self, lens: str = "risk", limit: int = 10, business_unit: str | None = None,
             criticality: str | None = None, adjustments: dict[str, list[dict[str, Any]]] | None = None) -> dict[str, Any]:
        """`adjustments`: per application, priority points from published security-context rules (added to the score)."""
        cfg = self.lenses[lens]
        terms = self.scores(lens)
        adjustments = adjustments or {}
        if adjustments:
            terms["base_score"] = terms["score"]
            bonus = pd.Series({k: sum(a["points"] for a in v) for k, v in adjustments.items()}, dtype=float)
            terms["score"] = (terms["score"] + bonus.reindex(terms.index).fillna(0)).clip(upper=100).round(1)
        med = self.medians()
        pool = self.metrics
        if business_unit:
            pool = pool[pool["business_unit"].str.lower() == business_unit.lower()]
        if criticality:
            pool = pool[pool["criticality"].str.lower() == criticality.lower()]
        ranked = terms.loc[pool.index].sort_values("score", ascending=False)
        top = ranked.head(max(1, min(int(limit), 25)))
        rows = []
        for i, app_id in enumerate(top.index, 1):
            m = self.metrics.loc[app_id]
            extra = ({"base_score": float(top.loc[app_id, "base_score"]), "context_adjustments": adjustments.get(app_id, [])}
                     if adjustments else {})
            rows.append({"rank": i, **self._identity(app_id), "score": float(top.loc[app_id, "score"]), **extra,
                         "metrics": {k: _num(m[k]) for k in cfg["columns"]} | {"open_vulns": int(m["open_vulns"])},
                         "contributions": {k: float(top.loc[app_id, k]) for k in cfg["weights"]},
                         "groups": {g: round(sum(float(top.loc[app_id, k]) for k in ks), 1) for g, ks in cfg["groups"].items()},
                         "drivers": self._drivers(app_id, terms, lens, med)})
        self._step("python", f"Score and rank ({cfg['label'].lower()})",
                   f"Normalised {len(cfg['weights'])} factors against the estate (value / 90th percentile, rates as is), weighted and "
                   f"summed to 0-100; ranked {len(ranked)} applications" + (f" in {business_unit}" if business_unit else "") + ".")
        scope = "across the enterprise" if not (business_unit or criticality) else "in " + " / ".join(x for x in (business_unit, criticality) if x)
        return {
            "type": "ranked_table", "entity_type": "application", "lens": lens, "lens_label": cfg["label"], "lens_description": cfg["description"],
            "title": f"Top {len(rows)} applications {scope}: {cfg['label'].lower()}", "scope": scope,
            "population": int(len(ranked)), "as_of": str(self.as_of),
            "columns": [{"key": k, "label": FACTORS[k].label, "short": FACTORS[k].short or FACTORS[k].label, "format": FACTORS[k].fmt}
                        for k in cfg["columns"]],
            "factors": [{"key": k, "label": FACTORS[k].label, "weight": w} for k, w in cfg["weights"].items()],
            "groups": list(cfg["groups"]),
            "medians": {k: _num(med[k]) for k in cfg["columns"]},
            "rows": rows, "excluded_domains": self.excluded("rank", lens),
        }

    def profile(self, app_id: str) -> dict[str, Any]:
        m = self.metrics.loc[app_id]
        med = self.medians()
        lenses = {}
        for lens, cfg in self.lenses.items():
            terms = self.scores(lens)
            order = terms["score"].rank(ascending=False, method="min")
            lenses[lens] = {"label": cfg["label"], "score": float(terms.loc[app_id, "score"]), "rank": int(order.loc[app_id]),
                            "of": int(len(terms)), "drivers": self._drivers(app_id, terms, lens, med, n=5),
                            "contributions": {k: float(terms.loc[app_id, k]) for k in cfg["weights"]}}
        v = self.vulns[self.vulns["application_id"] == app_id].copy()
        openv = v[v["is_open"]].copy()
        openv["sev_rank"] = openv["severity"].map(SEV_ORDER).fillna(9)
        openv = openv.sort_values(["sev_rank", "age_days"], ascending=[True, False])
        vuln_rows = [{"id": r.vulnerability_id, "cve": r.cve_id, "title": r.title, "severity": r.severity, "cvss": _num(r.cvss_score),
                      "age_days": _num(r.age_days), "sla_due": _d(r.sla_due_at),
                      "overdue_days": int((self.now - r.sla_due_at).days) if pd.notna(r.sla_due_at) and r.sla_due_at < self.now else 0,
                      "server": r.server_id, "recurrence": bool(r.is_recurrence)} for r in openv.head(25).itertuples()]
        # monthly trend: found vs remediated, and open backlog at month end
        months = pd.date_range(end=self.now.normalize(), periods=12, freq="MS", tz="UTC")
        trend = []
        for start in months:
            end = start + pd.offsets.MonthBegin(1)
            trend.append({"period": str(start.date()), "found": int(((v["detected_at"] >= start) & (v["detected_at"] < end)).sum()),
                          "remediated": int(((v["remediated_at"] >= start) & (v["remediated_at"] < end)).sum()),
                          "open_backlog": int(((v["detected_at"] < end) & (v["remediated_at"].isna() | (v["remediated_at"] >= end))
                                               & ~v["status"].eq("risk_accepted")).sum())})
        buckets = [(0, 30, "0-30 days"), (31, 60, "31-60"), (61, 90, "61-90"), (91, 180, "91-180"), (181, 100000, "180+")]
        aging = [{"bucket": lab, **{s: int(((openv["age_days"] >= lo) & (openv["age_days"] <= hi) & openv["severity"].eq(s)).sum())
                                    for s in ("critical", "high", "medium", "low")}} for lo, hi, lab in buckets]
        f = self.findings[(self.findings["application_id"] == app_id) & self.findings["status"].eq("open")].copy()
        f["sev_rank"] = f["severity"].map(SEV_ORDER).fillna(9)
        findings = [{"id": r.finding_id, "title": r.title, "severity": r.severity, "source": r.source, "found": _d(r.found_at),
                     "age_days": int((self.now - r.found_at).days) if pd.notna(r.found_at) else None}
                    for r in f.sort_values(["sev_rank", "found_at"]).head(15).itertuples()]
        inc = self.incidents[self.incidents["application_id"] == app_id].drop_duplicates("incident_id").sort_values("occurred_at", ascending=False)
        incidents = [{"id": r.incident_id, "title": r.title, "category": r.category, "severity": r.severity, "status": r.status,
                      "occurred": _d(r.occurred_at), "host": r.hostname} for r in inc.head(15).itertuples()]
        ids = [app_id]
        servers = self.ex.run(Q_SERVERS, {"ids": ids}, purpose=f"Servers hosting {m['name']}").rows
        vendors = (self.ex.run(Q_THIRD_PARTIES, {"ids": ids}, purpose=f"Third parties supporting {m['name']}'s business services").rows
                   if self.cross_domain else [])
        try:  # risk_exceptions is only readable when a domain pack registers it
            exceptions = self.ex.run(Q_EXCEPTIONS, {"ids": ids}, purpose=f"Risk exceptions for {m['name']}").rows
        except SQLValidationError:
            exceptions = []
        self._step("python", "Build the application profile",
                   f"Scored {m['name']} on both lenses, aged its {len(openv)} open vulnerabilities, built a 12-month found/remediated "
                   f"trend and linked {len(incidents)} incidents, {len(servers)} servers and {len({r['vendor_id'] for r in vendors})} third parties.")
        kpis = [{"key": k, "label": FACTORS[k].label, "value": _num(m[k]), "median": _num(med[k]), "format": FACTORS[k].fmt,
                 "worse": _worse(k, m[k], med[k])}
                for k in ("open_critical", "aged_90", "overdue", "sla_breach_rate", "remediation_rate", "mttr_days", "open_findings", "incidents_90")
                if k in self.factor_keys]
        return {
            "type": "entity_profile", "entity_type": "application", "as_of": str(self.as_of), "entity": self._identity(app_id),
            "title": f"{m['name']}: risk profile", "lenses": lenses, "kpis": kpis,
            "summary": {"open_vulns": int(m["open_vulns"]), "oldest_open_days": _num(m["oldest_open_days"]),
                        "incidents_90": int(m["incidents_90"]), "incidents_365": int(inc["incident_id"].nunique()) if len(inc) else 0,
                        "recurring": int(m["recurring"]), "backlog_growth": int(m["backlog_growth"])},
            "signals": self._signals(app_id, med),
            "vulnerabilities": vuln_rows, "trend": trend, "aging": aging, "findings": findings, "incidents": incidents,
            "servers": servers, "third_parties": _dedupe(vendors, "vendor_id"), "exceptions": exceptions,
            "excluded_domains": self.excluded(),
        }

    def _signals(self, app_id: str, med: dict[str, Any]) -> list[dict[str, Any]]:
        """Factors where this application stands out from the estate (above the 75th or 90th percentile)."""
        m, out = self.metrics.loc[app_id], []
        for k, f in FACTORS.items():
            if k == "exposure" or k not in self.factor_keys:
                continue
            col = self.metrics[k].astype(float).dropna()
            val = m[k]
            if val is None or (isinstance(val, float) and np.isnan(val)) or not len(col):
                continue
            if f.kind == "inverse_rate":
                p75, p90, bad = col.quantile(0.25), col.quantile(0.10), val
                level = "high" if bad <= p90 else ("medium" if bad <= p75 else None)
            else:
                p75, p90 = col.quantile(0.75), col.quantile(0.90)
                level = "high" if val >= p90 and val > 0 else ("medium" if val >= p75 and val > 0 else None)
            if level:
                out.append({"factor": k, "label": f.label, "level": level, "value": _num(val), "median": _num(med[k]),
                            "text": _singular(f.describe.format(v=self.fmt(k, val), m=self.fmt(k, med[k])), val if f.fmt == "int" else None),
                            "classification": "confirmed" if level == "high" else "potential",
                            "detection": (f"{'below the 10th' if level == 'high' else 'below the 25th'} percentile of the application estate"
                                          if f.kind == "inverse_rate" else
                                          f"{'above the 90th' if level == 'high' else 'above the 75th'} percentile of the application estate")})
        return sorted(out, key=lambda s: (s["level"] != "high", s["label"]))

    def compare(self, app_ids: list[str]) -> dict[str, Any]:
        med = self.medians()
        terms = {lens: self.scores(lens) for lens in self.lenses}
        keys = [k for k in ["open_critical", "open_high", "aged_90", "overdue", "sla_breach_rate", "remediation_rate", "mttr_days", "recurring",
                            "backlog_growth", "open_findings", "incidents_90", "exposure"] if k in self.factor_keys]
        p75 = {k: float(self.metrics[k].astype(float).quantile(0.25 if FACTORS[k].kind == "inverse_rate" else 0.75)) for k in keys}
        entities = []
        for a in app_ids:
            m = self.metrics.loc[a]
            entities.append({**self._identity(a), "scores": {lens: float(terms[lens].loc[a, "score"]) for lens in self.lenses},
                             "ranks": {lens: int(terms[lens]["score"].rank(ascending=False, method="min").loc[a]) for lens in self.lenses},
                             "metrics": {k: _num(m[k]) for k in keys},
                             "why": self._drivers(a, terms["risk"], "risk", med, n=3),
                             "why_remediation": self._drivers(a, terms["remediation"], "remediation", med, n=2)})
        matrix = []
        for k in keys:
            vals = [e["metrics"][k] for e in entities]
            finite = [x for x in vals if x is not None]
            worst = (min(finite) if FACTORS[k].kind == "inverse_rate" else max(finite)) if finite else None
            matrix.append({"factor": k, "label": FACTORS[k].label, "format": FACTORS[k].fmt, "median": _num(med[k]),
                           "values": vals, "worst": worst})
        # what each score is made of: the weighted factor points per application (stacked bar)
        groups = self.lenses["risk"]["groups"]
        chart = [{"name": e["name"], **{g: round(sum(float(terms["risk"].loc[e["id"], k]) for k in ks), 1) for g, ks in groups.items()}}
                 for e in entities]
        shared = []
        for k in keys:
            if k == "exposure":
                continue
            inv = FACTORS[k].kind == "inverse_rate"
            hits = [e for e in entities if e["metrics"][k] is not None and
                    ((e["metrics"][k] <= p75[k]) if inv else (e["metrics"][k] >= p75[k] and e["metrics"][k] > 0))]
            if len(hits) == len(entities) and len(entities) > 1:
                shared.append({"factor": k, "label": FACTORS[k].label,
                               "text": f"{'Both' if len(entities) == 2 else f'All {len(entities)}'} are in the worst quarter of the estate on {FACTORS[k].label}."})
        self._step("python", "Compare applications",
                   f"Lined up {len(keys)} metrics for {len(entities)} applications against enterprise medians and quartiles; "
                   f"found {len(shared)} shared weakness(es).")
        labels = [s["label"][0].lower() + s["label"][1:] if len(s["label"]) > 1 and s["label"][1].islower() else s["label"] for s in shared]
        if len(labels) > 4:
            labels = labels[:4] + [f"{len(labels) - 4} more metrics"]
        shared_summary = (f"{'Both' if len(entities) == 2 else f'All {len(entities)}'} are in the worst quarter of the estate on "
                          + (", ".join(labels[:-1]) + " and " + labels[-1] if len(labels) > 1 else labels[0]) + ".") if labels else ""
        return {"type": "comparison", "entity_type": "application", "as_of": str(self.as_of), "shared_summary": shared_summary,
                "title": "Comparison: " + ", ".join(e["name"] for e in entities), "entities": entities, "matrix": matrix,
                "chart": chart, "chart_series": list(groups), "shared": shared, "excluded_domains": self.excluded("compare")}


def _num(v: Any) -> Any:
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return round(float(v), 3)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def _singular(text: str, v: Any) -> str:
    if v is not None and not (isinstance(v, float) and np.isnan(v)) and float(v) == 1:
        for pl, sg in (("vulnerabilities", "vulnerability"), ("incidents", "incident"), ("findings", "finding")):
            text = text.replace(pl, sg, 1)
    return text


def _d(ts: Any) -> str | None:
    return None if ts is None or pd.isna(ts) else str(pd.Timestamp(ts).date())


def _worse(k: str, v: Any, med: Any) -> bool:
    if v is None or med is None or (isinstance(v, float) and np.isnan(v)):
        return False
    return (v < med) if FACTORS[k].kind == "inverse_rate" else (v > med)


def _dedupe(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    seen, out = set(), []
    for r in rows:
        if r[key] not in seen:
            seen.add(r[key])
            out.append(r)
    return out
