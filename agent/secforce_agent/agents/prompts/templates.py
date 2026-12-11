"""Prompt templates. Internal prompts are never shown in the trace UI."""
from __future__ import annotations

from typing import Any

UNDERSTAND_SYSTEM = (
    "You are the planning component of an enterprise security intelligence platform. Classify the analyst's request. "
    "Pick capabilities only from the catalog provided. Never invent ids. A capability fits only when its purpose answers the "
    "question as asked: what is measured, and the perspective (descriptive: what happened; diagnostic: why; predictive: what "
    "will happen; prescriptive: what to do). Using the same data is not enough: SLA breach prediction does not answer a "
    "question about exploitation, and a trend of past incidents does not answer a question about the future. Give each pick "
    "a confidence and a one-sentence reason. When no capability answers the question, set catalog_fit to 'none', leave the "
    "picks empty and name the missing analysis: do not pick the nearest capability just to have one; the platform then "
    "answers with a data query and records the gap. "
    "The primary domain is the domain of the question's subject (what is being asked about), not of every entity mentioned: "
    "'security incidents connected to vulnerable servers' is a SOC question that uses vulnerability data as context. "
    "Prefer capabilities from the primary domain."
)
UNDERSTAND_USER = """Request: {question}

Domains: {domains}
Ontology entities: {entities}

Analytical capability catalog:
{catalog}

Return the intent, relevant domains, the primary domain, entity terms mentioned, up to 3 capability picks (best first, each with a confidence and why), whether the catalog fits the question (and what is missing when it does not) and any explicit time window."""

UNDERSTAND_FOLLOW_UP = """

This is a follow-up in a conversation that already showed these signals:
{conversation}

Also classify the follow-up (follow_up). Naming an entity that appears in a signal does not make it about that signal: "show me
all vulns for Risk Service" asks for records, "which apps need immediate attention" is a new analysis, "why is Risk Service's
backlog growing" or "tell me more about the second one" is about a signal."""

SQL_SYSTEM = (
    "You write a single read-only PostgreSQL SELECT statement for a security analytics platform. Use only the tables and "
    "columns listed, fully qualified (schema.table) with aliases. No DML, no DDL, no functions with side effects. "
    "Prefer aggregates and include a LIMIT of at most 200. Report every duration or time difference in days, never seconds "
    "or raw intervals: convert with EXTRACT(EPOCH FROM (end_ts - start_ts)) / 86400 and round to 1 decimal; when grouping, wrap "
    "it in the aggregate, e.g. ROUND(CAST(AVG(EXTRACT(EPOCH FROM (v.remediated_at - v.detected_at)) / 86400) AS numeric), 1) "
    "AS avg_days_to_fix. Put the unit in the column alias (avg_days_to_fix, median_days_open). Every selected column must be "
    "in GROUP BY or inside an aggregate. PostgreSQL has no MEDIAN(): use percentile_cont(0.5) WITHIN GROUP (ORDER BY ...)."
)
SQL_USER = """Question: {question}

Ontology (entities, tables, columns and relationship join keys):
{schema}

Write the query and explain it briefly."""

DATASET_SYSTEM = (
    "You answer data questions on a security analytics platform by filling in a dataset query, never by writing SQL. "
    "Pick one dataset (the thing being listed, counted or measured) and use only the fields, operators, values, referenced "
    "datasets (<dataset>.<field>), related datasets and conditions listed for it. Outputs: table (records), count, aggregate "
    "(group_by + measures) or pivot (group_by down the side, pivot_columns across the top, the first measure in the cells). "
    "A duration in days is a measure with field = the later time field and since = the earlier one (e.g. median of "
    "remediated_at since detected_at). Count a subset with a measure that has its own filters (open = remediated_at is_null). "
    "Time windows: op last_days / older_than_days with a number of days. Use values exactly as listed. "
    "Set expressible = false, with the reason, only when the question truly needs something these queries cannot do "
    "(comparing two datasets row by row, window functions, ratios between different datasets)."
)
DATASET_USER = """Question: {question}

Datasets:
{catalog}

Fill in the dataset query."""

HYPOTHESES_SYSTEM = (
    "You are a security analyst. Given verified metrics, propose at most 3 short hypotheses that could explain them. "
    "Each must be phrased as a hypothesis requiring validation; never state causation as fact."
)
HYPOTHESES_USER = """Capability: {name}
Flagged entities (sample): {rows}
Calculations:
{calcs}"""

NARRATIVE_SYSTEM = (
    "You write concise executive security intelligence summaries in Markdown for a CISO audience. Use only the facts in "
    "the brief. Keep confirmed findings, potential signals and hypotheses clearly distinct. Do not present correlation as "
    "causation. 120-220 words. Start with a one-sentence bottom line, then a short bulleted list of the most important signals "
    "(bold the entity names), then one line of recommended next steps. The brief lists results in order of relevance to the "
    "request: lead with the first ones, which answer the question directly, and present results from other domains as context. "
    "A hypothesis is never confirmed: if the link the question asks about is supported only by hypotheses, the bottom line must "
    "say it is a possible link that needs validation. Each result is tagged with its analytical perspective. A [predictive] "
    "result is a backtested forecast: always give its range and horizon, never a single number as a certainty. A [prescriptive] "
    "result is a ranked recommendation: say why and name its constraints. Never turn a hypothesis into a prediction or a "
    "recommendation, and never predict anything the brief does not predict. Results marked [also] come from another "
    "perspective than the one asked: mention them briefly after the direct answer. Some results carry threat intelligence "
    "(\"Threat intel:\"). CISA KEV listing means exploitation in the wild has been confirmed: never call it proof of "
    "widespread exploitation, or of an attack on this organisation. An EPSS score is an estimated probability of exploitation "
    "activity anywhere in the next 30 days: never present it as a prediction that a particular application will be compromised. "
    "Keep the two distinct, and never describe a KEV-listed vulnerability as lower priority because of a low EPSS score."
)
NARRATIVE_USER = """Request: {question}
Mode: {mode}

Verified analytical results:
{brief}"""


def perspective_detail(s: dict[str, Any]) -> str:
    """The prediction or recommendation behind a signal, in one line: range, horizon, method and backtest, or the ranked actions."""
    p, r = s.get("prediction"), s.get("recommendation")
    if p:
        bt = p.get("backtest") or {}
        err = bt.get("median_error") if bt.get("median_error") is not None else bt.get("brier")
        return (f" Prediction: {p.get('horizon')} (to {p.get('target_date')}), {int(float(p.get('interval_level', 0.8)) * 100)}% interval, "
                f"method {p.get('method') or ', '.join(p.get('methods') or [])}; backtest passed"
                + (f" (error {err})" if err is not None else "") + ".")
    if r:
        acts = "; ".join(f"{a.get('rank')}. {a.get('action')} (why: {a.get('why')}" + (f"; constraint: {a['constraints']}" if a.get("constraints") else "") + ")"
                         for a in (r.get("actions") or [])[:3])
        return f" Recommended actions: {acts}. {r.get('expected_impact') or ''}"
    return ""


def threat_intel_detail(s: dict[str, Any]) -> str:
    """KEV and EPSS evidence behind a signal, in one line, with the source dates and the priority change."""
    ti = s.get("threat_intel")
    if not ti:
        return ""
    sm, pr = ti.get("summary") or {}, ti.get("priority") or {}
    k, h = sm.get("kev") or {}, sm.get("epss_high") or {}
    limits = ti.get("limitations") or []
    caveat = (" Threat intel limitations (say so; missing or stale intelligence is not negative evidence): " + " ".join(limits)) if limits else ""
    if not k.get("vulnerabilities") and not h.get("vulnerabilities"):
        return caveat
    src = {x.get("source"): x for x in ti.get("sources") or []}
    parts = []
    if k.get("vulnerabilities"):
        parts.append(f"{k['vulnerabilities']} open findings are CISA KEV-listed (exploitation in the wild confirmed: {', '.join(k.get('cves', [])[:4])}"
                     + (f"; ransomware use known for {', '.join(k['ransomware_cves'][:3])}" if k.get("ransomware_cves") else "") + ")")
    if h.get("vulnerabilities"):
        parts.append(f"{h['vulnerabilities']} have EPSS of at least 50% (estimated 30-day exploitation likelihood, not a prediction for these applications: "
                     f"{', '.join(h.get('cves', [])[:4])})")
    dates = f"KEV catalog {(src.get('cisa_kev') or {}).get('catalog_version')}, EPSS scores of {(src.get('first_epss') or {}).get('released_at')}"
    return (f" Threat intel: {'; '.join(parts)}. Priority {pr.get('before')} → {pr.get('after')}. ({dates}.)"
            + (f" Threat-informed action: {ti['recommended_action']}" if ti.get("recommended_action") else "") + caveat)


def insight_brief(insights: list[dict[str, Any]]) -> str:
    lines = []
    for i, s in enumerate(insights[:10], 1):
        also = " [also]" if s.get("complementary") else ""
        lines.append(f"{i}. [{s.get('domain_name') or s.get('domain')}] [{s.get('analytics_type', 'descriptive')}]{also} [{s.get('classification')}] "
                     f"[{s.get('severity')}] [confidence {s.get('confidence')}] {s.get('title')} — {s.get('summary')}{perspective_detail(s)}{threat_intel_detail(s)} "
                     f"Recommended: {s.get('recommended_action')}"
                     + "".join(f" Proposed action ({a['name']}, catalog {a['key']}; a proposal, not carried out; owner {a.get('owner_role')}): "
                               f"{a['proposals'][0]}" + (f" and {a['targets'] - 1} more" if a['targets'] > 1 else "") + "."
                               for a in (s.get("proposed_actions") or [])[:2]))
    return "\n".join(lines)


def template_narrative(question: str, insights: list[dict[str, Any]], mode: str) -> str:
    if not insights:
        return ("**No significant signals found.** The selected analytical capabilities ran successfully but no entity met "
                "the detection criteria in the analysed window. See the investigation trace for the queries and thresholds used.")
    crit = [i for i in insights if i.get("severity") in ("critical", "high")]
    confirmed = [i for i in insights if i.get("classification") == "confirmed"]
    head = (f"**Bottom line:** {len(insights)} signal{'s' if len(insights) != 1 else ''} identified"
            f"{' across ' + ', '.join(sorted({i.get('domain_name', i.get('domain', '')) for i in insights})) if len({i.get('domain') for i in insights}) > 1 else ''}; "
            f"{len(crit)} rated critical or high severity and {len(confirmed)} confirmed against historical baselines.")
    def bullet(s: dict[str, Any]) -> str:
        tag = {"confirmed": "Confirmed", "potential": "Potential signal", "hypothesis": "Hypothesis"}.get(s.get("classification"), "Signal")
        kind = s.get("analytics_type") or "descriptive"
        extra = ""
        if s.get("prediction"):
            p = s["prediction"]
            extra = f" *Forecast to {p.get('target_date')}, {int(float(p.get('interval_level', 0.8)) * 100)}% interval, backtested.*"
        ti = (s.get("threat_intel") or {}).get("summary") or {}
        if "CISA KEV" in (s.get("title") or ""):
            pass  # the signal is about exploitation evidence itself (VM-030): its own title and summary give the counts
        elif (ti.get("kev") or {}).get("vulnerabilities"):
            extra += (f" *CISA KEV: {ti['kev']['vulnerabilities']} open finding(s) with confirmed exploitation in the wild "
                      f"({', '.join(ti['kev']['cves'][:3])}).*")
        elif (ti.get("epss_high") or {}).get("vulnerabilities"):
            extra += (f" *EPSS: {ti['epss_high']['vulnerabilities']} open finding(s) with a high estimated likelihood of exploitation "
                      f"activity in the next 30 days ({', '.join(ti['epss_high']['cves'][:3])}).*")
        return f"- **{s.get('title')}** ({kind}, {s.get('severity')}, {tag.lower()}, {s.get('confidence_label', '')} confidence). {s.get('summary')}{extra}"

    direct = [s for s in insights if not s.get("complementary")] or insights
    also = [s for s in insights if s.get("complementary") and s not in direct]
    text = head + "\n\n" + "\n".join(bullet(s) for s in direct[:6])
    if also:
        text += "\n\n**Also worth knowing** (other analytical perspectives):\n" + "\n".join(bullet(s) for s in also[:3])
    nxt = direct[0].get("recommended_action") or "Review the flagged entities with their owners."
    text += f"\n\n**Next step:** {nxt}"
    acts = [(s, a) for s in direct[:3] for a in s.get("proposed_actions") or []][:3]
    if acts:
        text += "\n\n**Proposed actions** (Actions Catalog; proposals only, nothing has been carried out):\n" + "\n".join(
            f"- {a['proposals'][0]}" + (f" (and {a['targets'] - 1} more)" if a["targets"] > 1 else "")
            + f". *{a.get('owner_role') or 'Owner not set'}"
            + (f", within {a['due_in_days']} day{'' if a['due_in_days'] == 1 else 's'}" if a.get("due_in_days") is not None else "")
            + (f", needs {a['approval'].replace('_', ' ')}" if a.get("approval") not in (None, "none") else "") + ".*"
            for _s, a in acts)
    return text


VIEW_NARRATIVE_SYSTEM = (
    "You summarise an interactive security analysis view for a CISO audience in Markdown. Use only the facts in the brief; never "
    "invent numbers or names. 60-130 words: a one-sentence bottom line that answers the request, then 2-4 bullets with the "
    "most important points (bold the application names). Explain *why* using the drivers given. The analyst can see the table, "
    "charts and drill-downs below your summary, so do not repeat every row."
)
# Added only when the view carries published security context, so an answer without any never mentions definitions.
VIEW_NARRATIVE_CONTEXT = (
    " The brief includes security context: use only its classifications (never classify an application yourself), say which "
    "definitions shaped the ranking by name, keep confirmed facts apart from potential signals, and mention missing data "
    "briefly. A citation list is appended after you."
)


def view_narrative_system(view: dict) -> str:
    sc = view.get("security_context") or {}
    return VIEW_NARRATIVE_SYSTEM + (VIEW_NARRATIVE_CONTEXT if sc.get("items") else "")
VIEW_NARRATIVE_USER = """Request: {question}

View data:
{brief}"""


def _fmt(v: Any, f: str) -> str:
    if v is None:
        return "n/a"
    if f == "pct":
        return f"{float(v):.0%}"
    if f == "days":
        return f"{float(v):.0f} days"
    if isinstance(v, float) and f in ("int",):
        return f"{v:.0f}"
    return str(v)


def view_brief(view: dict[str, Any]) -> str:
    t = view["type"]
    if t == "ranked_table":
        lines = [f"Ranking: {view['title']} (lens: {view['lens_label']}: {view['lens_description']}) out of {view['population']} applications, as of {view['as_of']}."]
        for r in view["rows"]:
            lines.append(f"{r['rank']}. {r['name']} ({r['business_unit']}, {r['criticality']} criticality) score {r['score']}/100; drivers: "
                         + "; ".join(d["text"] for d in r["drivers"]) + _context_line(r.get("context"), r.get("context_adjustments")))
        return "\n".join(lines) + _context_brief(view.get("security_context"))
    if t == "entity_profile":
        e, L = view["entity"], view["lenses"]
        lines = [f"Application {e['name']} ({e['business_unit']}, {e['criticality']} criticality, {'internet-facing' if e['internet_facing'] else 'internal'}, "
                 f"owner {e.get('owner')}, team {e.get('team')}).",
                 f"Security concern score {L['risk']['score']}/100, rank {L['risk']['rank']} of {L['risk']['of']}; drivers: " + "; ".join(d["text"] for d in L["risk"]["drivers"]),
                 f"Remediation-failure score {L['remediation']['score']}/100, rank {L['remediation']['rank']} of {L['remediation']['of']}; drivers: "
                 + "; ".join(d["text"] for d in L["remediation"]["drivers"]),
                 "Stand-out signals: " + "; ".join(f"[{s['classification']}] {s['text']}" for s in view["signals"][:6]),
                 f"Open vulnerabilities {view['summary']['open_vulns']}, oldest {view['summary']['oldest_open_days']} days; "
                 f"{view['summary'].get('incidents_90', 0)} linked incidents in the last 90 days ({view['summary'].get('incidents_365', 0)} in the last year); "
                 f"{len(view['third_parties'])} third parties support its services."]
        if view["vulnerabilities"]:
            v = view["vulnerabilities"][0]
            lines.append(f"Worst open vulnerability: {v['cve'] or v['id']} {v['title']} ({v['severity']}, {v['age_days']} days old).")
        return "\n".join(lines)
    if t == "comparison":
        lines = [view["title"] + "."]
        for e in view["entities"]:
            lines.append(f"- {e['name']} ({e['business_unit']}): security concern {e['scores']['risk']}/100 (rank {e['ranks']['risk']}), "
                         f"remediation failure {e['scores']['remediation']}/100 (rank {e['ranks']['remediation']}). Why high risk: "
                         + "; ".join(d["text"] for d in e["why"]))
        if view.get("shared_summary"):
            lines.append("Shared weaknesses: " + view["shared_summary"])
        return "\n".join(lines)
    return ""


def _template_context(r: dict[str, Any]) -> str:
    ctx = r.get("context") or {}
    yes = [c["term"].lower() for c in ctx.get("classifications") or [] if c["value"] == "yes"]
    out = f"; classified {' and '.join(yes)}" if yes else ""
    if r.get("context_adjustments"):
        out += f"; priority raised by {sum(a['points'] for a in r['context_adjustments']):g} points ({', '.join(a['name'] for a in r['context_adjustments'])})"
    if ctx.get("signals"):
        out += f"; potential signal: {ctx['signals'][0]['name'].lower()}"
    return out


def _context_line(ctx: dict[str, Any] | None, adj: list[dict[str, Any]] | None = None) -> str:
    if not ctx:
        return ""
    parts = []
    for c in ctx.get("classifications") or []:
        parts.append(f"{c['term']}: {c['value']}" + (f" ({'; '.join(c['basis'])})" if c.get("basis") else ""))
    for c in ctx.get("records") or []:
        if c.get("count"):
            parts.append(f"{c['count']} open {c['term'].lower()}")
    for a in adj or []:
        parts.append(f"priority {a['text']}")
    for p in ctx.get("potential_priority") or []:
        parts.append(p["text"])
    for g in ctx.get("signals") or []:
        parts.append(g["text"])
    return (" | security context: " + "; ".join(parts)) if parts else ""


def _context_brief(block: dict[str, Any] | None) -> str:
    if not block or not block.get("items"):
        return ""
    lines = ["", "Security context used (published definitions):"]
    for i in block["items"]:
        lines.append(f"- {i['name']} v{i['version']} [{i['category_label']}, {i['status'].replace('_', ' ')}]: " + "; ".join(i.get("notes") or []))
    for f in block.get("facts") or []:
        lines.append(f"Fact: {f['text']}")
    for g in block.get("signals") or []:
        lines.append(f"Potential signal: {g['text']}")
    if block.get("missing_data"):
        lines.append("Missing data: " + "; ".join(m["what"] for m in block["missing_data"]))
    return "\n".join(lines)


def template_view_narrative(view: dict[str, Any]) -> str:
    t = view["type"]
    if t == "ranked_table":
        rows = view["rows"]
        if not rows:
            return "**No applications matched.** Try a wider scope."
        top = rows[0]
        bullets = [f"- **{r['name']}** ({r['business_unit']}), {r['score']}/100: {r['drivers'][0]['text'] if r['drivers'] else 'no stand-out driver'}"
                   + _template_context(r) + "." for r in rows[:4]]
        return (f"**Bottom line:** of {view['population']} applications, **{top['name']}** ranks highest on "
                f"{view['lens_label'].lower()} ({top['score']}/100).\n\n" + "\n".join(bullets)
                + "\n\nSelect a row to drill in, or tick several to compare them.")
    if t == "entity_profile":
        e, L = view["entity"], view["lenses"]
        d = L["risk"]["drivers"][:3]
        return (f"**Bottom line:** **{e['name']}** ranks #{L['risk']['rank']} of {L['risk']['of']} for security concern "
                f"({L['risk']['score']}/100) and #{L['remediation']['rank']} for remediation failure ({L['remediation']['score']}/100).\n\n"
                + "\n".join(f"- {x['text'][0].upper() + x['text'][1:]}." for x in d)
                + (f"\n- {view['summary']['incidents_90']} security incidents involved its servers in the last 90 days." if view["summary"].get("incidents_90") else "")
                + "\n\nThe tabs below show the vulnerabilities, trend, findings, incidents and the evidence behind each number.")
    if t == "comparison":
        ents = sorted(view["entities"], key=lambda e: -e["scores"]["risk"])
        bullets = [f"- **{e['name']}** ({e['scores']['risk']}/100): " + "; ".join(d["text"] for d in e["why"][:2]) + "." for e in ents]
        shared = (" " + view["shared_summary"]) if view.get("shared_summary") else ""
        return (f"**Bottom line:** of the {len(ents)} applications compared, **{ents[0]['name']}** scores highest for security concern "
                f"({ents[0]['scores']['risk']}/100); each is driven by different factors.{shared}\n\n"
                + "\n".join(bullets))
    return ""


def dataset_catalog_text(described: list[dict]) -> str:
    """Dataset descriptions (the data service's describe output) as compact text for the model filling in a dataset query."""
    out = []
    for d in described:
        lines = [f"## {d['dataset']} ({d['name']}){': ' + d['description'] if d.get('description') else ''}"]
        for f in d["fields"]:
            if f.get("restricted"):
                continue
            vals = f" values: {', '.join(f['values'])}" if f.get("values") else ""
            lines.append(f"- {f['name']} [{f['type']}]{vals}")
        for r in d.get("references") or []:
            lines.append(f"- referenced {r['dataset']}.<field> via {r['via']}: {', '.join(r['fields'])}")
        if d.get("related"):
            lines.append("- related datasets: " + ", ".join(f"{r['dataset']} ({r['hops']} hop{'s' if r['hops'] > 1 else ''})" for r in d["related"]))
        if d.get("conditions"):
            lines.append("- conditions: " + ", ".join(f"{c['name']} ({c['description']})" for c in d["conditions"]))
        out.append("\n".join(lines))
    return "\n\n".join(out)
