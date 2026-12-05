"""Executive dashboard: every number comes from the sample datasets (via governed queries) or from persisted analytical results."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from secforce_shared.core.db import get_db
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.models import Domain, Insight, Investigation, JobRun, ScheduledJob
from secforce_shared.data_access.asof import get_as_of

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

Q = {
    "vuln_backlog": """
        SELECT CAST(g.d AS date) AS period,
          COUNT(v.vulnerability_id) FILTER (WHERE v.detected_at <= g.d AND (v.remediated_at IS NULL OR v.remediated_at > g.d)) AS open_total,
          COUNT(v.vulnerability_id) FILTER (WHERE v.severity IN ('critical', 'high') AND v.detected_at <= g.d AND (v.remediated_at IS NULL OR v.remediated_at > g.d)) AS open_critical_high,
          COUNT(v.vulnerability_id) FILTER (WHERE v.detected_at <= g.d AND v.remediated_at IS NULL AND v.sla_due_at < g.d) AS overdue
        FROM generate_series(CAST(:as_of AS timestamp) - interval '182 days', CAST(:as_of AS timestamp), interval '14 days') AS g(d)
        CROSS JOIN secdata.vulnerabilities v
        GROUP BY g.d ORDER BY g.d""",
    "remediation_rate": """
        SELECT CAST(date_trunc('month', g.d) AS date) AS period,
          (SELECT COUNT(*) FROM secdata.vulnerabilities v WHERE date_trunc('month', v.detected_at) = date_trunc('month', g.d)) AS detected,
          (SELECT COUNT(*) FROM secdata.vulnerabilities v WHERE date_trunc('month', v.remediated_at) = date_trunc('month', g.d)) AS remediated
        FROM generate_series(date_trunc('month', CAST(:as_of AS timestamp)) - interval '11 months', date_trunc('month', CAST(:as_of AS timestamp)), interval '1 month') AS g(d)
        ORDER BY 1""",
    "incident_volume": """
        WITH w AS (SELECT CAST(g.d AS date) AS period FROM generate_series(date_trunc('week', CAST(:as_of AS timestamp)) - interval '25 weeks',
                   date_trunc('week', CAST(:as_of AS timestamp)) - interval '1 week', interval '1 week') AS g(d))
        SELECT w.period,
          COUNT(i.incident_id) AS total,
          COUNT(i.incident_id) FILTER (WHERE i.severity = 'critical') AS critical,
          COUNT(i.incident_id) FILTER (WHERE i.severity = 'high') AS high,
          COUNT(i.incident_id) FILTER (WHERE i.severity = 'medium') AS medium,
          COUNT(i.incident_id) FILTER (WHERE i.severity = 'low') AS low
        FROM w LEFT JOIN secdata.security_incidents i ON i.occurred_at >= w.period AND i.occurred_at < w.period + 7
        GROUP BY w.period ORDER BY w.period""",
    "incident_severity": """
        SELECT i.severity, COUNT(*) AS incidents
        FROM secdata.security_incidents i
        WHERE i.occurred_at >= CAST(:as_of AS date) - 90
        GROUP BY i.severity""",
    "vendor_risk": """
        SELECT h.snapshot_date AS period, ROUND(AVG(h.risk_score), 1) AS all_vendors,
          ROUND(AVG(h.risk_score) FILTER (WHERE v.criticality = 'critical'), 1) AS critical_vendors,
          COUNT(*) FILTER (WHERE h.risk_score >= 65) AS high_risk_count
        FROM secdata.vendor_risk_history h JOIN secdata.vendors v ON v.vendor_id = h.vendor_id
        WHERE h.snapshot_date > CAST(:as_of AS date) - 365
        GROUP BY h.snapshot_date ORDER BY h.snapshot_date""",
    "top_apps": """
        SELECT a.application_id, a.name, a.criticality,
          COUNT(*) FILTER (WHERE v.remediated_at IS NULL AND v.severity IN ('critical', 'high')) AS open_critical_high,
          COUNT(*) FILTER (WHERE v.remediated_at IS NULL AND v.sla_due_at < CAST(:as_of AS date)) AS overdue
        FROM secdata.applications a JOIN secdata.vulnerabilities v ON v.application_id = a.application_id
        GROUP BY a.application_id, a.name, a.criticality
        ORDER BY open_critical_high DESC, overdue DESC LIMIT 8""",
    "top_vendors": """
        SELECT v.vendor_id, v.name, v.criticality, v.current_risk_score, v.risk_rating,
          (SELECT COUNT(*) FROM secdata.vendor_findings f WHERE f.vendor_id = v.vendor_id AND f.resolved_at IS NULL) AS open_findings
        FROM secdata.vendors v ORDER BY v.current_risk_score DESC LIMIT 8""",
    "kpis": """
        SELECT
          (SELECT COUNT(*) FROM secdata.vulnerabilities v WHERE v.remediated_at IS NULL) AS open_vulns,
          (SELECT COUNT(*) FROM secdata.vulnerabilities v WHERE v.remediated_at IS NULL AND v.sla_due_at < CAST(:as_of AS date)) AS overdue_vulns,
          (SELECT COUNT(*) FROM secdata.security_incidents i WHERE i.occurred_at >= CAST(:as_of AS date) - 30) AS incidents_30d,
          (SELECT COUNT(*) FROM secdata.security_incidents i WHERE i.resolved_at IS NULL) AS open_incidents,
          (SELECT COUNT(*) FROM secdata.vendors vd WHERE vd.current_risk_score >= 65) AS high_risk_vendors,
          (SELECT COUNT(*) FROM secdata.vendor_findings f WHERE f.resolved_at IS NULL AND f.severity = 'critical') AS open_critical_vendor_findings""",
}

DOMAIN_CHARTS = {"vulnerability": ["vuln_backlog", "remediation_rate", "top_apps"], "soc": ["incident_volume", "incident_severity"],
                 "third_party": ["vendor_risk", "top_vendors"]}


def _latest_insights(db: Session, domain: str | None) -> list[Insight]:
    """Latest insight per capability (current signal state), plus recent cross-domain hypotheses."""
    sql = text("""SELECT DISTINCT ON (COALESCE(capability_id, title)) id FROM insights
                  WHERE created_at > now() - interval '30 days'
                  ORDER BY COALESCE(capability_id, title), created_at DESC""")
    ids = [r[0] for r in db.execute(sql)]
    rows = db.scalars(select(Insight).where(Insight.id.in_(ids))).all() if ids else []
    if domain and domain != "all":
        rows = [r for r in rows if r.domain == domain]
    return sorted(rows, key=lambda r: -r.priority_score)


@router.get("")
def dashboard(domain: str = "all", db: Session = Depends(get_db)) -> dict[str, Any]:
    ex = QueryExecutor(db, max_rows=500)
    as_of = get_as_of(ex)
    wanted = [k for d, ks in DOMAIN_CHARTS.items() if domain in ("all", d) for k in ks] + ["kpis"]
    charts: dict[str, Any] = {}
    for k in wanted:
        try:
            charts[k] = ex.run(Q[k], {"as_of": as_of}, purpose=f"Dashboard: {k}").rows
        except Exception as e:  # keep the dashboard usable if one chart fails
            charts[k] = {"error": str(e).splitlines()[0][:200]}
    if isinstance(charts.get("remediation_rate"), list):
        for r in charts["remediation_rate"]:
            r["rate"] = round(r["remediated"] / r["detected"], 3) if r.get("detected") else None
    insights = _latest_insights(db, domain)
    sev = {k: sum(1 for i in insights if i.severity == k) for k in ("critical", "high", "medium", "low")}
    doms = {d.key: d.name for d in db.scalars(select(Domain))}
    by_domain = []
    for dk, dn in doms.items():
        if domain not in ("all", dk):
            continue
        row = {"domain": dn, "key": dk}
        for s in ("critical", "high", "medium", "low"):
            row[s] = sum(1 for i in insights if i.domain == dk and i.severity == s)
        by_domain.append(row)
    worsening = [i for i in insights if i.trend_direction == "worsening"]
    recent = db.scalars(select(Investigation).order_by(Investigation.started_at.desc()).limit(8)).all()
    jobs = db.scalars(select(ScheduledJob).order_by(ScheduledJob.next_run_at.asc().nulls_last())).all()
    runs = db.scalars(select(JobRun).order_by(JobRun.started_at.desc()).limit(8)).all()
    jobnames = {j.id: j.name for j in jobs}
    return {
        "as_of": str(as_of), "domain": domain,
        "kpis": (charts.get("kpis") or [{}])[0] if isinstance(charts.get("kpis"), list) else {},
        "signals": {"total": len(insights), **sev, "worsening": len(worsening),
                    "confirmed": sum(1 for i in insights if i.classification == "confirmed"),
                    "hypotheses": sum(1 for i in insights if i.classification == "hypothesis")},
        "top_signals": [{"id": i.id, "title": i.title, "domain": i.domain, "severity": i.severity, "confidence": i.confidence,
                         "classification": i.classification, "priority": i.priority_score, "trend_direction": i.trend_direction,
                         "investigation_id": i.investigation_id, "capability_id": i.capability_id, "created_at": i.created_at.isoformat()}
                        for i in insights[:10]],
        "worsening_trends": [{"id": i.id, "title": i.title, "domain": i.domain, "severity": i.severity,
                              "change": ((i.payload or {}).get("trend") or {}).get("deterioration_pct"),
                              "label": ((i.payload or {}).get("trend") or {}).get("label")} for i in worsening[:6]],
        "risk_by_domain": by_domain,
        "charts": {k: v for k, v in charts.items() if k != "kpis"},
        "recent_investigations": [{"id": r.id, "mode": r.mode, "question": r.question, "status": r.status, "domains": r.domains,
                                   "started_at": r.started_at.isoformat(), "duration_ms": r.duration_ms} for r in recent],
        "jobs": [{"id": j.id, "name": j.name, "enabled": j.enabled, "frequency": j.frequency, "last_status": j.last_status,
                  "next_run_at": j.next_run_at.isoformat() if j.next_run_at else None,
                  "last_run_at": j.last_run_at.isoformat() if j.last_run_at else None} for j in jobs[:8]],
        "recent_runs": [{"id": r.id, "job_id": r.job_id, "job_name": jobnames.get(r.job_id), "status": r.status, "signals_found": r.signals_found,
                         "started_at": r.started_at.isoformat()} for r in runs],
    }
