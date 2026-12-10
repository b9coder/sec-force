"""CISA KEV and FIRST EPSS as enrichment of internally generated signals.

KEV and EPSS are not capabilities and do not produce signals of their own. After a capability has produced its
signals, `enrich_signals` finds the open vulnerabilities behind each vulnerability-related signal, attaches the KEV
and EPSS evidence of those that are confirmed to affect the installed product and version, and raises the signal's
priority with the reasons. `threat_intel_factors` gives the same evidence to the risk-based ranking (VM-026, VM-027,
VM-029) as a weight on each finding. Both use `secforce_shared.threat_intel.assess`, the one place the rules live.

All reads go through the governed executor (the threat-intel tables are registered in the vulnerability ontology).
When the tables are not loaded, signals are left as they are.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any

import pandas as pd

from secforce_agent.analytics.context import AnalysisContext
from secforce_agent.analytics.functions import _frame, analytic_function
from secforce_agent.investigation.catalog import all_entities, plural
from secforce_shared.threat_intel import assess
from secforce_shared.threat_intel.feeds import epss_link, kev_link, nvd_link

log = logging.getLogger("secforce.threat_intel")

# Signal entity id column -> the expression that selects that entity's vulnerabilities.
SCOPE = {
    "application_id": "v.application_id", "team_id": "a.team_id", "owner_id": "a.owner_id", "server_id": "v.server_id",
    "hostname": "sv.hostname", "cve_id": "v.cve_id", "component": "v.component", "category": "v.category",
    "vulnerability_id": "v.vulnerability_id",
}
SERIES_SCOPE = {"team": "t.name", "business_unit": "a.business_unit"}  # forecasts name their series by team or business unit
ESTATE_ENTITIES = {"enterprise", "severity"}
MAX_VULN_ROWS = 300

VULN_SQL = """
SELECT {key} AS entity_id, v.vulnerability_id, v.cve_id, v.title, v.component, v.severity, v.cvss_score,
  v.application_id, a.name AS application, a.criticality, a.internet_facing, v.server_id, sv.hostname,
  sv.criticality AS server_criticality, t.name AS team,
  CAST(:as_of AS date) - CAST(v.detected_at AS date) AS age_days,
  CAST(v.sla_due_at AS date) AS sla_due_at,
  CASE WHEN v.sla_due_at < CAST(:as_of AS date) THEN 1 ELSE 0 END AS is_overdue,
  m.mapping_status, m.mapping_reason, m.vendor, m.product, m.installed_version, m.affected_versions, m.kev_listed AS kev_known,
  m.epss_available
FROM secdata.vulnerabilities v
JOIN secdata.applications a ON a.application_id = v.application_id
LEFT JOIN secdata.teams t ON t.team_id = a.team_id
LEFT JOIN secdata.servers sv ON sv.server_id = v.server_id
LEFT JOIN secdata.threat_intel_mapping m ON m.cve_id = v.cve_id AND m.component = v.component
WHERE v.status = 'open'{where}
"""


class _Intel:
    """KEV records, EPSS history and feed metadata, read once per executor."""

    def __init__(self, executor) -> None:
        self.ex = executor
        sources = executor.run("SELECT source, name, url, catalog_version, released_at, fetched_at, record_count, mode, note, status, enabled, "
                               "last_attempt_at, stale_after_hours, last_error FROM secdata.threat_intel_sources", {},
                               purpose="Threat intelligence: feed versions, fetch times and sync status").rows
        stamps = ("released_at", "fetched_at", "last_attempt_at")
        self.sources = {r["source"]: {k: (str(v) if v is not None and k in stamps else v) for k, v in r.items()} for r in sources}
        self.freshness, self.limitations = freshness(sources)
        self.kev: dict[str, dict[str, Any]] = {}
        self.epss: dict[str, list[tuple[str, float, float]]] = {}
        self._loaded: set[str] = set()

    def load(self, cves: set[str]) -> None:
        need = sorted(c for c in cves - self._loaded if c)
        if not need:
            return
        for r in self.ex.run("SELECT cve_id, vendor_project, product, vulnerability_name, date_added, due_date, known_ransomware_campaign_use, "
                             "required_action, short_description, notes, catalog_version FROM secdata.threat_intel_kev WHERE cve_id = ANY(:cves)",
                             {"cves": need}, purpose="Threat intelligence: CISA KEV records", max_rows=len(need) + 5).rows:
            self.kev[r["cve_id"]] = r
        for r in self.ex.run("SELECT cve_id, score_date, epss, percentile FROM secdata.threat_intel_epss WHERE cve_id = ANY(:cves) "
                             "ORDER BY cve_id, score_date", {"cves": need}, purpose="Threat intelligence: FIRST EPSS scores and history",
                             max_rows=len(need) * 40 + 10).rows:
            self.epss.setdefault(r["cve_id"], []).append((str(r["score_date"]), float(r["epss"]), float(r["percentile"])))
        self._loaded |= set(need)

    def evidence(self, cve: str, mapping_status: str | None) -> dict[str, Any]:
        """KEV and EPSS evidence of one CVE, with its links and timestamps. Scores are included only when mapped."""
        k = self.kev.get(cve)
        pts = self.epss.get(cve) or []
        out: dict[str, Any] = {"kev_listed": bool(k), "kev_ransomware": bool(k and (k.get("known_ransomware_campaign_use") or "").lower() == "known"),
                               "epss": None, "epss_percentile": None, "epss_date": None, "epss_trend": None}
        if k:
            out["kev"] = {"listed": True, "date_added": str(k["date_added"]) if k.get("date_added") else None,
                          "due_date": str(k["due_date"]) if k.get("due_date") else None,
                          "ransomware": out["kev_ransomware"], "ransomware_use": k.get("known_ransomware_campaign_use"),
                          "vendor_project": k.get("vendor_project"), "product": k.get("product"), "name": k.get("vulnerability_name"),
                          "required_action": k.get("required_action"), "description": k.get("short_description"),
                          "catalog_version": k.get("catalog_version"), "url": kev_link(cve)}
        if pts:
            d, e, p = pts[-1]
            trend = assess.epss_trend([(x[0], x[1]) for x in pts])
            out.update(epss=e, epss_percentile=p, epss_date=d, epss_trend=(trend or {}).get("direction"))
            out["epss_detail"] = {"epss": e, "percentile": p, "date": d, "tier": assess.epss_tier(e), "trend": trend, "url": epss_link(cve)}
        out["mapping_status"] = mapping_status
        return out


LABELS = {"cisa_kev": "CISA KEV", "first_epss": "FIRST EPSS"}
ABSENCE = {"cisa_kev": "a finding not shown as KEV-listed may still be on the current catalog",
           "first_epss": "findings without a current EPSS score are not evidence of low exploitation likelihood"}


def freshness(rows: list[dict[str, Any]], now: datetime | None = None) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """How current each intelligence source is, and the limitations to disclose. Missing or stale intelligence is never
    read as negative evidence: the limitation says so."""
    now = now or datetime.now(timezone.utc)
    by = {r["source"]: r for r in rows}
    out: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    for key, label in LABELS.items():
        r = by.get(key)
        fetched = _ts(r.get("fetched_at")) if r else None
        limit = int((r or {}).get("stale_after_hours") or 48)
        age = round((now - fetched).total_seconds() / 3600, 1) if fetched else None
        if r is None or fetched is None:
            state = "unavailable"
        elif (r.get("enabled") is False):
            state = "disabled"
        elif age is not None and age > limit:
            state = "stale"
        elif (r.get("status") or "active") == "failed":
            state = "failed"
        else:
            state = "current"
        out[key] = {"source": key, "label": label, "state": state, "fetched_at": fetched.isoformat() if fetched else None, "age_hours": age,
                    "stale_after_hours": limit, "status": (r or {}).get("status"), "last_error": (r or {}).get("last_error"),
                    "mode": (r or {}).get("mode")}
        if state == "unavailable":
            notes.append(f"{label} data is not available, so it was not used: {ABSENCE[key]}.")
        elif state == "disabled":
            notes.append(f"{label} synchronization is disabled; its data was last refreshed {_age(age)} ago and may be out of date: {ABSENCE[key]}.")
        elif state == "stale":
            notes.append(f"{label} data is stale (last refreshed {_age(age)} ago, beyond the {limit}-hour freshness threshold): {ABSENCE[key]}.")
        elif state == "failed":
            notes.append(f"The latest {label} synchronization failed; the last successfully ingested data ({_age(age)} old) was used.")
    return out, notes


def _ts(v: Any) -> datetime | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _age(hours: float | None) -> str:
    if hours is None:
        return "an unknown time"
    return f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"


def _intel(executor) -> _Intel | None:
    cached = getattr(executor, "_threat_intel", None)
    if cached is not None:
        return cached or None
    try:
        intel = _Intel(executor)
    except Exception as e:  # tables not loaded or not registered: no enrichment
        log.info("threat intelligence not available: %s", str(e).splitlines()[0][:200])
        intel = False
    try:
        setattr(executor, "_threat_intel", intel)
    except Exception:
        pass
    return intel or None


# ----------------------------------------------------------------------------- ranking factor
@analytic_function("threat_intel_factors", "Add CISA KEV and FIRST EPSS evidence and a threat weight to each open finding "
                   "(only for CVEs confirmed to affect the installed product and version)", kind="python")
def threat_intel_factors(ctx: AnalysisContext, input: str = "metrics", cve_column: str = "cve_id", component_column: str = "component",
                         output: str | None = None, **_):
    df = _frame(ctx, input).copy()
    defaults = {"kev_listed": 0, "kev_ransomware": 0, "kev_date_added": None, "epss": None, "epss_percentile": None, "epss_trend": None,
                "mapping_status": None, "threat_weight": 1.0, "threat_why": ""}
    for k, v in defaults.items():
        df[k] = v
    intel = _intel(ctx.executor)
    if intel is None or df.empty or cve_column not in df:
        ctx.frames[output or input] = df
        ctx.calculations.append("Threat intelligence (KEV, EPSS) not loaded: every finding keeps a threat weight of 1.0")
        return {"enriched": 0}
    pairs = sorted({(str(r[cve_column]), str(r.get(component_column))) for r in df.to_dict(orient="records") if r.get(cve_column)})
    status = {}
    try:
        rows = ctx.executor.run("SELECT cve_id, component, mapping_status FROM secdata.threat_intel_mapping WHERE cve_id = ANY(:cves)",
                                {"cves": sorted({c for c, _ in pairs})}, purpose="Threat intelligence: product and version mapping").rows
        status = {(r["cve_id"], r["component"]): r["mapping_status"] for r in rows}
    except Exception:
        pass
    intel.load({c for (c, comp) in pairs if status.get((c, comp)) == "mapped"})
    recs = []
    for r in df.to_dict(orient="records"):
        st = status.get((str(r.get(cve_column)), str(r.get(component_column))))
        ev = intel.evidence(str(r.get(cve_column)), st) if st == "mapped" else {"mapping_status": st}
        w, why = assess.finding_weight(ev)
        recs.append({"kev_listed": int(bool(ev.get("kev_listed"))), "kev_ransomware": int(bool(ev.get("kev_ransomware"))),
                     "kev_date_added": (ev.get("kev") or {}).get("date_added"), "epss": ev.get("epss"), "epss_percentile": ev.get("epss_percentile"),
                     "epss_trend": ev.get("epss_trend"), "mapping_status": st, "threat_weight": w, "threat_why": "; ".join(why)})
    add = pd.DataFrame(recs, index=df.index)
    for c in add.columns:
        df[c] = add[c]
    ctx.frames[output or input] = df
    n_kev, n_epss = int((df.kev_listed == 1).sum()), int(((df.threat_weight > 1) & (df.kev_listed == 0)).sum())
    for note in intel.limitations:
        ctx.calculations.append(f"Limitation: {note}")
    ctx.calculations.append(f"Threat weight from CISA KEV and FIRST EPSS on {len(df)} open findings: {n_kev} KEV-listed (weight "
                            f"{assess.KEV_WEIGHT}+), {n_epss} with EPSS of at least {assess.EPSS_ELEVATED:.0%}; findings whose CVE is not "
                            "confirmed to affect the installed product and version keep weight 1.0")
    return {"enriched": n_kev + n_epss, "kev": n_kev}


# ----------------------------------------------------------------------------- exploitation likelihood (VM-030)
@analytic_function("exploitation_outlook", "Summarise exploitation evidence of the open findings: KEV-listed findings still open, "
                   "EPSS likelihood, exposure, how widely each CVE is spread, and the expected number of CVEs with exploitation activity",
                   kind="python")
def exploitation_outlook(ctx: AnalysisContext, input: str = "metrics", cve_column: str = "cve_id", output: str | None = None, **_):
    """Runs after `threat_intel_factors`. Adds per finding: `exploit_likelihood` (1.0 for a KEV-listed CVE, otherwise its EPSS
    score; empty when the CVE is not confirmed on the installed product and version), `evidence` (in words),
    `cve_open_findings` and `cve_applications` (how widely the CVE is open). Adds values for the signal's text.

    Wording rules (secforce_shared.threat_intel.assess): KEV means exploited in the wild, not widespread exploitation or an
    attack on this organisation; EPSS is a 30-day likelihood of exploitation activity anywhere, not a prediction that a
    particular application will be compromised. A KEV finding counts as certain exploitation activity whatever its EPSS
    score. Findings without a confirmed product and version mapping, or without current scores, are not evidence of low risk.
    """
    df = _frame(ctx, input).copy()
    for c, v in {"kev_listed": 0, "kev_ransomware": 0, "epss": None, "mapping_status": None}.items():
        if c not in df:
            df[c] = v
    if df.empty:
        ctx.frames[output or input] = df
        ctx.values.update(kev_open_findings=0, kev_cves=0, epss_findings=0, high_epss_findings=0, exposed_findings=0,
                          expected_cves=0.0, confirmed_cves=0, unconfirmed_findings=0)
        return {"findings": 0}
    mapped = df["mapping_status"].astype(str).eq("mapped")
    kev = pd.to_numeric(df["kev_listed"], errors="coerce").fillna(0).astype(int).eq(1) & mapped
    epss = pd.to_numeric(df["epss"], errors="coerce").where(mapped)
    df["exploit_likelihood"] = epss.where(~kev, 1.0)
    df["evidence"] = [("CISA KEV: exploited in the wild" + (", used in ransomware campaigns" if int(r.get("kev_ransomware") or 0) else "")) if k
                      else (f"EPSS {e:.0%} (30-day exploitation likelihood)" if e == e and e is not None else "")
                      for k, e, r in zip(kev, epss, df.to_dict(orient="records"))]
    if cve_column in df:
        g = df.groupby(cve_column)
        df["cve_open_findings"] = g[cve_column].transform("size")
        df["cve_applications"] = g["application_id"].transform("nunique") if "application_id" in df else df["cve_open_findings"]
    with_ev = df["exploit_likelihood"].ge(assess.EPSS_ELEVATED)
    exposed = with_ev & (df.get("internet_facing", pd.Series(False, index=df.index)).fillna(False).astype(bool)
                         | df.get("criticality", pd.Series("", index=df.index)).astype(str).eq("critical"))
    cves = df[mapped].drop_duplicates(cve_column) if cve_column in df else df[mapped]
    cve_kev = cves[cve_column].isin(df.loc[kev, cve_column]) if cve_column in df else pd.Series(False, index=cves.index)
    expected = float(pd.to_numeric(cves.loc[~cve_kev, "epss"], errors="coerce").fillna(0).sum())
    widest = df[with_ev].sort_values("cve_applications", ascending=False).head(1) if "cve_applications" in df else df.head(0)
    ctx.values.update(
        kev_open_findings=int(kev.sum()), kev_cves=int(df.loc[kev, cve_column].nunique()) if cve_column in df else int(kev.sum()),
        kev_ransomware_findings=int((kev & pd.to_numeric(df["kev_ransomware"], errors="coerce").fillna(0).astype(int).eq(1)).sum()),
        epss_findings=int((with_ev & ~kev).sum()), high_epss_findings=int((epss.ge(assess.EPSS_HIGH) & ~kev).sum()),
        exposed_findings=int(exposed.sum()), expected_cves=round(expected, 2), confirmed_cves=int(len(cves)),
        kev_confirmed_cves=int(cve_kev.sum()), epss_confirmed_cves=int(len(cves) - int(cve_kev.sum())), unconfirmed_findings=int((~mapped).sum()),
        widest_cve=(widest[cve_column].iloc[0] if len(widest) else None),
        widest_cve_applications=(int(widest["cve_applications"].iloc[0]) if len(widest) else 0))
    ctx.frames[output or input] = df
    v = ctx.values
    ctx.calculations.append(f"Exploitation evidence on {len(df)} open findings: {v['kev_open_findings']} on CISA KEV ({v['kev_cves']} CVEs), "
                            f"{v['epss_findings']} more with an EPSS score of at least {assess.EPSS_ELEVATED:.0%} "
                            f"({v['high_epss_findings']} at {assess.EPSS_HIGH:.0%} or more); {v['exposed_findings']} of them are on "
                            "internet-facing or critical applications")
    ctx.calculations.append(f"Expected number of CVEs with exploitation activity in the next 30 days = sum of EPSS over the "
                            f"{v['confirmed_cves'] - v['kev_confirmed_cves']} confirmed CVEs not on KEV = {expected:.1f}; the "
                            f"{v['kev_confirmed_cves']} KEV-listed CVEs are already exploited in the wild. {assess.EPSS_MEANING}")
    ctx.calculations.append(assess.KEV_MEANING)
    if v["unconfirmed_findings"]:
        ctx.calculations.append(f"Limitation: {v['unconfirmed_findings']} open findings have no confirmed product and version mapping, so "
                                "KEV and EPSS were not applied to them; that is not evidence that they are unlikely to be exploited")
    return {"kev": v["kev_open_findings"], "epss": v["epss_findings"], "expected_cves": v["expected_cves"]}


# ----------------------------------------------------------------------------- signal enrichment
def _scope(sig: dict[str, Any], cap: dict[str, Any]) -> tuple[str | None, list[str] | None, str]:
    """(entity key expression, ids, description) of the vulnerabilities behind a signal; ids None = the whole estate."""
    p = cap.get("parameters") or {}
    ent = (p.get("entity") or sig.get("entity_type") or "").split(".")[0]
    idc = p.get("id_column")
    if ent in ESTATE_ENTITIES or (not idc and not sig.get("affected_entities")):
        return None, None, "all open vulnerabilities"
    key = SERIES_SCOPE.get(ent) if idc == "series" else SCOPE.get(idc or "")
    if key is None:
        return "skip", None, ""
    ents = all_entities(sig, idc, ent)
    ids = [str(e["id"]) for e in ents if e.get("id") is not None]
    if not ids:
        return "skip", None, ""
    label = (p.get("id_column") == "component" and "component") or ("CVE" if idc == "cve_id" else ent.replace("_", " "))
    return key, ids, f"open vulnerabilities of the {len(ids)} {label if len(ids) == 1 else plural(label)} in this signal"


def _relevant(sig: dict[str, Any], cap: dict[str, Any]) -> bool:
    if sig.get("kind") == "hypothesis":
        return False
    tables = set(sig.get("data_sources") or [])
    return (cap.get("domain") == "vulnerability" and "secdata.vulnerabilities" in tables) or "secdata.vulnerabilities" in tables


def enrich_signals(signals: list[dict[str, Any]], cap: dict[str, Any], executor, as_of: date,
                   population: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Attach KEV/EPSS evidence to each vulnerability-related signal and raise its priority with the reasons.
    Returns the queries it ran (for the signal's SQL trail)."""
    targets = [s for s in signals if _relevant(s, cap)]
    if not targets:
        return []
    intel = _intel(executor)
    if intel is None:
        return []
    q0 = len(executor.log)
    for s in targets:
        try:
            block = _enrich_one(s, cap, executor, intel, as_of, population if s.get("population") else None)
        except Exception as e:
            log.warning("threat intelligence enrichment failed for %s: %s", cap.get("id"), str(e).splitlines()[0][:200])
            continue
        if block:
            s["threat_intel"] = block
            if block["priority"]["uplift"] > 0:
                s["priority"] = block["priority"]["after"]
    return executor.log[q0:]


def _enrich_one(sig: dict[str, Any], cap: dict[str, Any], executor, intel: _Intel, as_of: date,
                population: dict[str, Any] | None = None) -> dict[str, Any] | None:
    key, ids, scope_label = _scope(sig, cap)
    if key == "skip":
        return None
    where = f" AND {key} = ANY(:ids)" if ids is not None else ""
    sql = VULN_SQL.format(key=key or "'estate'", where=where)
    params: dict[str, Any] = {"as_of": as_of, **({"ids": ids} if ids is not None else {})}
    if population:  # the signal was computed over a working set: its enrichment reads only that set too
        from secforce_shared.data_access.population import restrict

        sql, extra, _ = restrict(sql, population)
        params.update(extra)
    res = executor.run(sql, params, purpose="Threat intelligence: open vulnerabilities behind the signal and their product mapping", max_rows=20000)
    rows = res.rows
    if not rows:
        return None
    intel.load({r["cve_id"] for r in rows if r.get("mapping_status") == "mapped"})
    findings = []
    for r in rows:
        st = r.get("mapping_status") or "no_intel"
        ev = intel.evidence(r["cve_id"], st) if st == "mapped" else {"mapping_status": st, "kev_listed": False}
        findings.append({**r, **ev, "mapping_status": st, "internet_facing": bool(r.get("internet_facing"))})
    mapped = [f for f in findings if f["mapping_status"] == "mapped" and (f.get("kev_listed") or f.get("epss") is not None)]
    with_intel = [f for f in findings if f["mapping_status"] != "no_intel" or f.get("kev_known") or f.get("epss_available")]

    uplift = assess.signal_uplift(mapped)
    before = float(sig.get("priority") or 0.0)
    after = round(min(100.0, before + uplift["points"]), 1)

    # per CVE (only CVEs with some intelligence; synthetic or unscored ids are counted, not listed)
    cves: dict[str, dict[str, Any]] = {}
    for f in with_intel:
        c = cves.setdefault(f["cve_id"], {
            "cve_id": f["cve_id"], "title": f.get("title"), "component": f["component"], "vendor": f.get("vendor"), "product": f.get("product"),
            "installed_version": f.get("installed_version"), "affected_versions": f.get("affected_versions"),
            "mapping_status": f["mapping_status"], "mapping_label": assess.MAPPING_LABELS.get(f["mapping_status"]), "mapping_reason": f.get("mapping_reason"),
            "enriched": f["mapping_status"] == "mapped", "severity": f.get("severity"), "cvss_score": _f(f.get("cvss_score")),
            "nvd_url": nvd_link(f["cve_id"]), "open_vulnerabilities": 0, "applications": set(), "servers": set(), "entities": set(),
            "overdue": 0, "max_age_days": 0, "internet_facing": 0, "critical_applications": 0})
        c["open_vulnerabilities"] += 1
        c["applications"].add(f.get("application"))
        if f.get("hostname"):
            c["servers"].add(f["hostname"])
        c["entities"].add(str(f.get("entity_id")))
        c["overdue"] += int(f.get("is_overdue") or 0)
        c["max_age_days"] = max(c["max_age_days"], int(f.get("age_days") or 0))
        c["internet_facing"] += int(bool(f.get("internet_facing")))
        c["critical_applications"] += int(f.get("criticality") == "critical")
        if c["enriched"] and "kev" not in c and "epss" not in c:
            if f.get("kev"):
                c["kev"] = f["kev"]
                c["kev_statement"] = assess.kev_statement(f["cve_id"], f["kev"])
            if f.get("epss_detail"):
                c["epss"] = f["epss_detail"]
                c["epss_statement"] = assess.epss_statement(f["cve_id"], f["epss_detail"])
            w, why = assess.finding_weight(f)
            c["threat_weight"], c["threat_why"] = w, why
            if f.get("kev") and assess.epss_tier(f.get("epss")) == "low":
                c["note"] = "EPSS is low, but the CVE stays prioritised: confirmed exploitation (KEV) is not outweighed by a low likelihood estimate."
    cve_list = []
    for c in cves.values():
        c["applications"] = sorted(x for x in c["applications"] if x)
        c["servers"] = sorted(c["servers"])
        c["entities"] = sorted(c["entities"])
        c["application_count"], c["server_count"] = len(c["applications"]), len(c["servers"])
        c["applications"], c["servers"] = c["applications"][:12], c["servers"][:12]
        cve_list.append(c)
    order = {"mapped": 0, "product_mismatch": 1, "version_not_affected": 2, "version_unverified": 3, "unmapped_component": 4}
    cve_list.sort(key=lambda c: (order.get(c["mapping_status"], 9), not (c.get("kev") or {}).get("listed"),
                                 -((c.get("epss") or {}).get("epss") or 0), -c["open_vulnerabilities"]))

    # per entity of the signal
    names = {str(e.get("id")): e.get("name") for e in all_entities(sig, (cap.get("parameters") or {}).get("id_column"), sig.get("entity_type"))}
    by_ent: dict[str, dict[str, Any]] = {}
    for f in findings:
        e = by_ent.setdefault(str(f.get("entity_id")), {"id": str(f.get("entity_id")), "name": names.get(str(f.get("entity_id"))) or str(f.get("entity_id")),
                                                       "open_vulnerabilities": 0, "kev_vulnerabilities": 0, "high_epss_vulnerabilities": 0,
                                                       "max_epss": None, "kev_cves": set()})
        e["open_vulnerabilities"] += 1
        if f["mapping_status"] == "mapped" and f.get("kev_listed"):
            e["kev_vulnerabilities"] += 1
            e["kev_cves"].add(f["cve_id"])
        if f["mapping_status"] == "mapped" and assess.epss_tier(f.get("epss")) == "high":
            e["high_epss_vulnerabilities"] += 1
        if f["mapping_status"] == "mapped" and f.get("epss") is not None:
            e["max_epss"] = max(e["max_epss"] or 0.0, f["epss"])
    entities = []
    for e in by_ent.values():
        e["kev_cves"] = sorted(e["kev_cves"])
        entities.append(e)
    entities.sort(key=lambda e: (-e["kev_vulnerabilities"], -e["high_epss_vulnerabilities"], -(e["max_epss"] or 0), -e["open_vulnerabilities"]))

    # individual vulnerabilities with intelligence, for the drill-down
    vulns = []
    for f in sorted(with_intel, key=lambda f: (f["mapping_status"] != "mapped", not f.get("kev_listed"), -(f.get("epss") or 0), -(f.get("age_days") or 0))):
        vulns.append({"vulnerability_id": f["vulnerability_id"], "cve_id": f["cve_id"], "component": f["component"], "product": f.get("product"),
                      "installed_version": f.get("installed_version"), "severity": f.get("severity"), "cvss_score": _f(f.get("cvss_score")),
                      "application_id": f.get("application_id"), "application": f.get("application"), "criticality": f.get("criticality"),
                      "internet_facing": f.get("internet_facing"), "server_id": f.get("server_id"), "hostname": f.get("hostname"),
                      "team": f.get("team"), "age_days": int(f.get("age_days") or 0), "sla_due_at": str(f.get("sla_due_at") or "") or None,
                      "is_overdue": bool(f.get("is_overdue")), "mapping_status": f["mapping_status"],
                      "kev_listed": bool(f.get("kev_listed")) if f["mapping_status"] == "mapped" else False,
                      "kev_ransomware": bool(f.get("kev_ransomware")) if f["mapping_status"] == "mapped" else False,
                      "epss": f.get("epss") if f["mapping_status"] == "mapped" else None,
                      "epss_percentile": f.get("epss_percentile") if f["mapping_status"] == "mapped" else None,
                      "epss_trend": f.get("epss_trend") if f["mapping_status"] == "mapped" else None})
        if len(vulns) >= MAX_VULN_ROWS:
            break

    kev_f = [f for f in mapped if f.get("kev_listed")]
    epss_high = [f for f in mapped if not f.get("kev_listed") and assess.epss_tier(f.get("epss")) == "high"]
    epss_elev = [f for f in mapped if not f.get("kev_listed") and assess.epss_tier(f.get("epss")) == "elevated"]
    not_enriched: dict[str, int] = {}
    for c in cve_list:
        if not c["enriched"]:
            not_enriched[c["mapping_status"]] = not_enriched.get(c["mapping_status"], 0) + c["open_vulnerabilities"]
    summary = {
        "open_vulnerabilities": len(findings), "cves": len({f["cve_id"] for f in findings}),
        "enriched_vulnerabilities": len(mapped), "enriched_cves": len({f["cve_id"] for f in mapped}),
        "kev": {"vulnerabilities": len(kev_f), "cves": sorted({f["cve_id"] for f in kev_f}),
                "ransomware_cves": sorted({f["cve_id"] for f in kev_f if f.get("kev_ransomware")}),
                "internet_facing": sum(1 for f in kev_f if f.get("internet_facing")),
                "critical_applications": sum(1 for f in kev_f if f.get("criticality") == "critical"),
                "overdue": sum(1 for f in kev_f if f.get("is_overdue"))},
        "epss_high": {"vulnerabilities": len(epss_high), "cves": sorted({f["cve_id"] for f in epss_high})},
        "epss_elevated": {"vulnerabilities": len(epss_elev), "cves": sorted({f["cve_id"] for f in epss_elev})},
        "epss_rising_cves": sorted({f["cve_id"] for f in mapped if f.get("epss_trend") == "rising"}),
        "not_enriched": not_enriched,
        "no_intel_vulnerabilities": sum(1 for f in findings if f["mapping_status"] == "no_intel"),
    }
    return {
        "scope": scope_label,
        "sources": [intel.sources[s] for s in ("cisa_kev", "first_epss", "nvd") if s in intel.sources],
        "freshness": intel.freshness,
        "limitations": intel.limitations,
        "summary": summary,
        "priority": {"before": before, "after": after, "uplift": round(after - before, 1), "points": uplift["points"],
                     "capped": uplift["capped"], "reasons": uplift["parts"], "rule": _rule_text()},
        "statement": _statement(summary, uplift, sig, intel.limitations),
        "recommended_action": _action(kev_f, epss_high, intel),
        "interpretation": {"kev": assess.KEV_MEANING, "epss": assess.EPSS_MEANING},
        "cves": cve_list[:40],
        "entities": entities[:50],
        "vulnerabilities": vulns,
        "vulnerabilities_truncated": len(with_intel) > len(vulns),
        "as_of": str(as_of),
    }


def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _rule_text() -> str:
    p = assess.POINTS
    return (f"Priority points added (capped at {assess.MAX_UPLIFT}, never subtracted): KEV-listed finding +{p['kev']}, ransomware use "
            f"+{p['ransomware']}, KEV on an internet-facing application +{p['kev_exposed']}, KEV on a critical application "
            f"+{p['kev_critical_asset']}; EPSS of at least {assess.EPSS_HIGH:.0%} +{p['epss_high']} (+{p['epss_high_with_kev']} alongside KEV), "
            f"at least {assess.EPSS_ELEVATED:.0%} +{p['epss_elevated']}, rising EPSS +{p['rising']}; aging or overdue critical findings with "
            f"KEV or high EPSS on critical applications +{p['aging_critical_threat']}. Only open findings whose CVE is confirmed to affect "
            "the installed product and version count.")


def _statement(summary: dict[str, Any], uplift: dict[str, Any], sig: dict[str, Any], limitations: list[str] | None = None) -> str:
    k, h = summary["kev"], summary["epss_high"]
    caveat = (" Threat intelligence is incomplete or out of date (see the limitations), so this is not evidence that these findings are "
              "not exploited.") if limitations else ""
    if not uplift["points"]:
        if summary["enriched_vulnerabilities"]:
            return ("The open findings behind this signal have threat intelligence, but none is on CISA KEV or has an elevated EPSS score, "
                    "so its priority is unchanged." + caveat)
        return ("None of the open findings behind this signal is confirmed to match a CISA KEV entry or an EPSS score, so its priority is unchanged."
                + caveat)
    parts = []
    if k["vulnerabilities"]:
        n = k["vulnerabilities"]
        parts.append(f"{n} of its open findings ({', '.join(k['cves'][:4])}) {'is' if n == 1 else 'are'} on CISA KEV: exploitation in the wild is "
                     "confirmed, so the slow remediation this signal reports leaves known-exploited weaknesses open")
    if h["vulnerabilities"]:
        n = h["vulnerabilities"]
        parts.append(f"{n} {'other ' if k['vulnerabilities'] else ''}finding{'' if n == 1 else 's'} ({', '.join(h['cves'][:4])}) {'has' if n == 1 else 'have'} an EPSS "
                     f"score of at least {assess.EPSS_HIGH:.0%}, a high estimated likelihood of exploitation activity in the next 30 days")
    elif summary["epss_elevated"]["vulnerabilities"] and not k["vulnerabilities"]:
        parts.append(f"{summary['epss_elevated']['vulnerabilities']} findings have an elevated EPSS score")
    return "Priority raised: " + "; ".join(parts) + ". KEV confirms past exploitation; EPSS is an estimate, not a prediction that these applications will be compromised."


def _action(kev_f: list[dict[str, Any]], epss_high: list[dict[str, Any]], intel: _Intel) -> str | None:
    if kev_f:
        cves = sorted({f["cve_id"] for f in kev_f})
        apps = sorted({f.get("application") for f in kev_f if f.get("application")})
        req = (intel.kev.get(cves[0]) or {}).get("required_action") or "apply the vendor's mitigations"
        return (f"Remediate the {len(kev_f)} KEV-listed finding(s) first ({', '.join(cves[:4])}{' and more' if len(cves) > 4 else ''}) on "
                f"{len(apps)} application(s), starting with internet-facing and critical ones. CISA's required action: {req}")
    if epss_high:
        cves = sorted({f["cve_id"] for f in epss_high})
        return (f"Bring forward the {len(epss_high)} finding(s) with high EPSS ({', '.join(cves[:4])}) within their SLA, and watch them: "
                "a high EPSS score is a reason to act early, not evidence of an attack.")
    return None
