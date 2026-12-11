"""Data requests: "show me / list / export the <records> [of|on|for <named thing>]".

The analytical pipeline answers questions with signals; a data request also wants the records themselves. This module
turns such a question into a governed record retrieval over the ontology, with no free-form SQL:

  1. target   the entity whose records are wanted (the earliest entity the question mentions: "vulns" -> vulnerability)
  2. anchor   a named instance the records must relate to ("pro-db-0077" -> server SRV0077), found by matching the question
              against the display names / ids of entities within a few relationship hops of the target
  3. path     the shortest chain of executable ontology relationships from the anchor to the target, executed hop by hop
              through each relationship's registered implementation (validated, allowlisted, read-only)
  4. filters  low-cardinality attribute values the question names ("critical", "open", "production")
  5. records  one SELECT over the target's table (plus display names of the entities it references), built and run by the
              data service (mcp-server) under the effective policy (row cap, denied attributes masked)
  6. profile  a deterministic summary of the returned records (breakdowns, open/overdue, age, scores), shown with them

The result is a `data_table` analysis view with an `export` spec: the server re-runs exactly that SQL and those bound
parameters for a CSV download (app.api.exports), so a download always matches what the agent retrieved.

Reading records (named records in the question, relationship hops, the selection itself) is the data service's job: this
module calls its internal REST API (secforce_shared.data_service_client) and copies the queries it ran into the agent's
executor log, so the answer's evidence trail still lists them. Planning (which entity, which filters) stays here.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timezone
from typing import Any

from secforce_shared import data_service_client as data_service
from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.ontology.graph import AS_OF_END, CONDITIONS, MAX_HOPS, MAX_IDS, _graph, _neighbourhood, _path, _plural  # noqa: F401
from secforce_shared.ontology.service import OntologyService

log = logging.getLogger(__name__)

EXTRACT = re.compile(r"\b(list|listing|export|download|extract|csv|excel|spreadsheet|records?|rows|raw data|data for|dump|enumerate|"
                     r"(show|give|get|fetch|pull|display)( me)?( a| the)?( full| complete)?( list of| all( the)?| every| each)?|"
                     r"(find|see|view)( me)? (a list of|all|every|the list))\b")
AGGREGATE = re.compile(r"\b(most|least|longest|shortest|fastest|slowest|highest|lowest|best|worst|top \d+|how many|count of|number of|average|mean|median|per|trend|over time|compare|rank|breakdown|"
                       r"distribution|by (team|owner|severity|business unit|month|week|quarter))\b")
EXPLICIT = re.compile(r"\b(list|export|download|extract|csv|excel|spreadsheet|records|raw data|dump|all (the )?\w+ (for|on|of|in|associated|linked|related))\b")
PREVIEW_ROWS = 200
# Forward-looking wording (the predictive perspective's): records describe the present, so such a question goes to the capabilities.
FORWARD = re.compile(r"\b(will (be|get|become|miss|breach)|likely to|going to|expected to|at risk of|predict\w*|forecast\w*|"
                     r"next (\d+ )?(day|week|month|quarter|year)s?)\b")
# A judgement no filter expresses ("apps which require immediate attention", "the riskiest servers"): an analysis that ranks,
# not every record of that kind.
ATTENTION = re.compile(r"\b(need|needs|needing|require|requires|requiring|deserv\w*|warrant\w*)\b(\W+\w+){0,2}\W+(attention|action|focus)\b|"
                       r"\b(riskiest|most at risk|most urgent|urgent(ly)?|prioriti[sz]\w*|immediate attention|worry about|"
                       r"biggest (risk|problem|concern)s?|most (critical|concerning|exposed|vulnerable))\b")
MAX_FILTER_COLUMNS = 6
MAX_DISTINCT = 12
SCOPE_COLUMNS = ("component", "category", "cve_id", "scanner", "business_unit", "industry")


def wants_records(question: str, category: str | None, has_approved_query: bool) -> bool:
    """Does the question ask for the records themselves (alone or before analysis)?"""
    q = (question or "").lower()
    if ATTENTION.search(q) and not re.search(r"\b(export|download|csv|excel|spreadsheet|raw data|dump)\b", q):
        return False  # "show me apps which require immediate attention": rank them, do not list them all
    if category in ("diagnostic", "discovery", "unsupported") or has_approved_query:
        return bool(EXPLICIT.search(q)) and category not in ("unsupported",) and not has_approved_query
    if EXPLICIT.search(q):
        return True
    if re.search(FORWARD, q):  # "vulns which will be exploited in the next 30 days": a prediction, not records that exist today
        return False
    if re.match(r"\s*(which|what|why|how|who|when|where|is|are|does|do|has|have|can)\b", q):  # analytical questions, not record requests
        return False
    return bool(EXTRACT.search(q)) and not AGGREGATE.search(q)


# ----------------------------------------------------------------------------- planning
def _filters(onto: OntologyService, ex: QueryExecutor, target, question: str) -> list[dict[str, Any]]:
    """Attribute values named in the question, from the target's low-cardinality text columns."""
    skip = {target.primary_key, target.display_attribute}
    cols = [a.column_name or a.name for a in target.attributes
            if (a.data_type or "string").lower() in ("string", "text", "varchar") and (a.column_name or a.name) not in skip
            and not (a.column_name or a.name).endswith(("_id", "_name", "name", "title", "description", "hostname", "_at"))]
    cols = cols[:MAX_FILTER_COLUMNS]
    if not cols:
        return []
    sql = "\nUNION ALL\n".join(f"SELECT '{c}' AS col, CAST(t.{c} AS text) AS val FROM {target.source_table} t GROUP BY t.{c}" for c in cols)
    try:
        rows = ex.run(sql, {}, purpose=f"Read the filterable values of {target.name}", max_rows=2000).rows
    except Exception as e:  # pragma: no cover
        log.warning("filter value lookup failed: %s", e)
        return []
    values: dict[str, list[str]] = {}
    for r in rows:
        if r["val"] is not None:
            values.setdefault(r["col"], []).append(r["val"])
    ql = question.lower()
    out, used = [], set()
    for c in cols:  # a word filters one column only ("critical" -> criticality, not also risk_rating)
        vals = values.get(c, [])
        if len(vals) > MAX_DISTINCT:
            continue
        hit = [v for v in vals if len(v) >= 3 and v.lower() not in used and re.search(rf"(?<![a-z0-9]){re.escape(v.lower())}(?![a-z0-9])", ql)]
        used.update(v.lower() for v in hit)
        if hit:
            out.append({"column": c, "values": hit})
    return out


def conditions(onto: OntologyService, target_key: str, question: str) -> list[str]:
    t = onto.entity(target_key)
    cols = {a.column_name or a.name for a in t.attributes} if t else set()
    q = question.lower()
    return [k for k, (rx, need, _sql, _l) in CONDITIONS.items() if rx.search(q) and set(need) <= cols]


def _words(e) -> list[str]:
    ws = {e.name.lower(), _plural(e.name), e.key.replace("_", " ")} | {str(x).lower() for x in (e.synonyms or [])}
    return sorted(ws, key=len, reverse=True)


def _phrase(col: str) -> str:
    return r"[\s_-]?".join(re.escape(w) for w in col.lower().split("_") if w)


def segments(onto: OntologyService, ex: QueryExecutor, question: str, target, edges) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Conditions on the attributes of related things: "internet facing apps", "production servers", "tier 1 vendors".

    Returns (segments on related entities, boolean filters on the target itself, the question with matched phrases removed so
    "critical" in "critical applications" is not also read as the vulnerabilities' severity).
    """
    ql = question.lower()
    near = {k: d for k, d in _neighbourhood(edges, target.key).items() if d <= 2}
    segs: list[dict[str, Any]] = []
    target_bools: list[dict[str, Any]] = []
    spans: list[tuple[int, int]] = []
    value_cols: list[tuple[Any, str]] = []
    for key in near:
        e = onto.entity(key)
        if not e:
            continue
        words = "|".join(re.escape(w) for w in _words(e))
        mentioned = re.search(rf"(?<![a-z])({words})(?![a-z])", ql) is not None
        where: list[dict[str, Any]] = []
        labels: list[str] = []
        for a in e.attributes:
            col = a.column_name or a.name
            dt = (a.data_type or "string").lower()
            if dt in ("boolean", "bool"):
                if key == target.key and col in {c for k, (_r, need, _s, _l) in CONDITIONS.items() for c in need}:
                    continue  # covered by a named condition (recurring)
                m = re.search(rf"(?<![a-z])(non[\s-]?|not\s+|no\s+)?{_phrase(col.removeprefix('is_'))}(?![a-z])", ql)
                if m and (key == target.key or mentioned):
                    val = not m.group(1)
                    spans.append(m.span())
                    if key == target.key:
                        target_bools.append({"column": col, "values": ["true" if val else "false"]})
                    else:
                        where.append({"column": col, "op": "bool", "value": val})
                        labels.append(("" if val else "non-") + col.removeprefix("is_").replace("_", "-"))
            elif key != target.key and mentioned and dt in ("string", "text", "integer") and col not in (e.primary_key, e.display_attribute) \
                    and not col.endswith(("_id", "_at", "name", "hostname", "address")):
                value_cols.append((e, col))
        if where:
            segs.append({"entity": key, "where": where, "label": " ".join(labels) + " " + _plural(e.name)})
    # value conditions: "<value> [word] <entity word>" ("critical applications", "production servers", "tier 1 vendors")
    if value_cols:
        sql = "\nUNION ALL\n".join(f"SELECT '{e.key}' AS entity, '{c}' AS col, CAST(v{i}.{c} AS text) AS val FROM {e.source_table} v{i} GROUP BY v{i}.{c}"
                                    for i, (e, c) in enumerate(value_cols[:12]))
        try:
            rows = ex.run(sql, {}, purpose="Read filterable values of related entities", max_rows=3000).rows
        except Exception as err:  # pragma: no cover
            log.warning("related value lookup failed: %s", err)
            rows = []
        vals: dict[tuple[str, str], list[str]] = {}
        for r in rows:
            if r["val"] is not None:
                vals.setdefault((r["entity"], r["col"]), []).append(r["val"])
        for (ek, col), vs in vals.items():
            if len(vs) > MAX_DISTINCT:
                continue
            e = onto.entity(ek)
            words = "|".join(re.escape(w) for w in _words(e))
            for v in vs:
                lab = f"{col.replace('_', ' ')} {v}" if v.isdigit() else v
                pat = rf"(?<![a-z0-9])({re.escape(col.replace('_', ' '))}\s+)?{re.escape(v.lower())}(?:[\s-]+[a-z]+)?[\s-]+({words})(?![a-z])"
                m = re.search(pat, ql)
                if m and len(v) >= (1 if v.isdigit() else 3):
                    spans.append(m.span())
                    seg = next((x for x in segs if x["entity"] == ek), None)
                    if seg is None:
                        seg = {"entity": ek, "where": [], "label": _plural(e.name)}
                        segs.append(seg)
                    w = next((x for x in seg["where"] if x["column"] == col), None)
                    if w:
                        w["values"].append(v)
                    else:
                        seg["where"].append({"column": col, "op": "in", "values": [v]})
                    seg["label"] = f"{lab} {seg['label']}"
    for sg in segs:
        p = _path(edges, sg["entity"], target.key)
        sg["path"] = [{"relationship": r.key, "forward": f} for r, f in p] if p else None
    segs = [sg for sg in segs if sg["path"] is not None]
    rest = ql
    for a, b in sorted(spans, reverse=True):
        rest = rest[:a] + " " * (b - a) + rest[b:]
    return segs, target_bools, rest


def _service(ex: QueryExecutor, fn, *args: Any, **kw: Any) -> dict[str, Any]:
    """Call the data service; its queries join the agent's evidence trail. Refusals come back as the errors callers handle."""
    try:
        out = fn(*args, **kw)
    except data_service.DataServiceRefused as e:
        raise (PermissionError if e.kind == "permission" else LookupError)(str(e)) from None
    for q in out.pop("queries", None) or []:
        ex.log.append({**q, "via": "data service"})
    return out


def find_anchors(onto: OntologyService, ex: QueryExecutor, question: str, candidates: dict[str, int]) -> list[dict[str, Any]]:
    """Named instances in the question (display names or ids of the candidate entities), found by the data service."""
    try:
        return _service(ex, data_service.find_anchors, question, dict(candidates))["anchors"]
    except data_service.DataServiceUnavailable as e:
        log.warning("anchor lookup failed: %s", e)
        return []


def _hop_ids(onto: OntologyService, ex: QueryExecutor, path: list[dict[str, Any]], ids: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    out = _service(ex, data_service.hop_ids, path, list(ids))
    return out["ids"], out["hops"]


def plan(onto: OntologyService, ex: QueryExecutor, question: str) -> dict[str, Any] | None:
    subject = onto.resolve_subject(question)
    if subject is None:
        return None
    target = onto.entity(subject.key)
    if target is None:
        return None
    edges = _graph(onto)
    near = _neighbourhood(edges, target.key)
    segs, target_bools, rest = segments(onto, ex, question, target, edges)
    anchors = find_anchors(onto, ex, question, near)
    anchor = None
    for a in anchors:
        p = _path(edges, a["entity"], target.key)
        if p is not None:  # plain JSON: the plan lives in the (checkpointed) agent state
            anchor = {**a, "path": [{"relationship": r.key, "forward": fwd} for r, fwd in p]}
            break
    filters = _filters(onto, ex, target, rest) + target_bools
    return {"target": target.key, "target_name": target.name, "subject_matched_on": subject.matched_on, "anchor": anchor, "filters": filters,
            "segments": segs,
            "conditions": conditions(onto, target.key, question),
            "other_anchors": [{"entity": a["entity"], "names": a["names"][:5]} for a in anchors if not anchor or a["entity"] != anchor["entity"]][:5]}


# ----------------------------------------------------------------------------- execution
def related_ids(onto: OntologyService, ex: QueryExecutor, anchor: dict[str, Any], entity_key: str, limit: int = 25) -> list[str]:
    """Ids of `entity_key` instances related to the anchor (e.g. the applications on a named server), for scoping analyses."""
    if anchor["entity"] == entity_key:
        return list(anchor["ids"])[:limit]
    p = _path(_graph(onto), anchor["entity"], entity_key)
    if not p:
        return []
    ids, _ = _hop_ids(onto, ex, [{"relationship": r.key, "forward": f} for r, f in p], list(anchor["ids"]))
    return ids[:limit]


def profile(rows: list[dict[str, Any]], columns: list[str], *, as_of: date | None, label: str) -> dict[str, Any]:
    """Deterministic summary of the retrieved records: what is worth knowing before reading them row by row."""
    import pandas as pd

    if not rows:
        return {"highlights": [], "breakdowns": []}
    df = pd.DataFrame(rows)
    hl: list[str] = []
    breakdowns = []
    for c in [c for c in ("severity", "status", "criticality", "environment", "priority", "category", "risk_tier", "state") if c in df.columns]:
        vc = df[c].fillna("unknown").astype(str).value_counts()
        if 1 < len(vc) <= 12 or c == "severity":
            order = ["critical", "high", "medium", "low"] if c == "severity" else list(vc.index)
            items = [{"value": k, "count": int(vc[k])} for k in order if k in vc.index] + [{"value": k, "count": int(v)} for k, v in vc.items() if k not in order]
            breakdowns.append({"column": c, "items": items})
            hl.append(f"By {c.replace('_', ' ')}: " + ", ".join(f"{i['count']} {i['value']}" for i in items[:6]))
    now = pd.Timestamp(as_of or datetime.now(timezone.utc).date(), tz="UTC")
    open_mask = None
    if "remediated_at" in df.columns:
        open_mask = df["remediated_at"].isna()
    elif "status" in df.columns:
        open_mask = df["status"].astype(str).str.lower().isin(["open", "in_progress", "new", "reopened", "investigating", "pending"])
    if open_mask is not None:
        hl.append(f"{int(open_mask.sum())} of {len(df)} still open")
    for due in ("sla_due_at", "due_date", "due_at"):
        if due in df.columns and open_mask is not None:
            d = pd.to_datetime(df[due], utc=True, errors="coerce")
            over = int((open_mask & (d < now)).sum())
            if over:
                hl.append(f"{over} open past their due date")
            break
    for c in ("detected_at", "created_at", "opened_at", "first_seen"):
        if c in df.columns:
            d = pd.to_datetime(df[c], utc=True, errors="coerce")
            sub = d[open_mask] if open_mask is not None else d
            sub = sub.dropna()
            if len(sub):
                age = (now - sub).dt.days
                hl.append(f"{'Open ' if open_mask is not None else ''}{label} age: median {int(age.median())} days, oldest {int(age.max())} days "
                          f"(since {sub.min().date().isoformat()})")
            break
    for c, what in (("application_name", "applications"), ("server_hostname", "servers"), ("component", "components"), ("scanner", "scanners"),
                    ("vendor_legal_name", "vendors"), ("analyst", "analysts")):
        if c in df.columns:
            vc = df[c].dropna().astype(str).value_counts()
            if len(vc) > 1:
                breakdowns.append({"column": c, "items": [{"value": k, "count": int(v)} for k, v in vc.head(12).items()]})
                hl.append(f"Spread across {len(vc)} {what}: " + ", ".join(f"{k} ({v})" for k, v in vc.head(4).items())
                          + (f" and {len(vc) - 4} more" if len(vc) > 4 else ""))
    for c in ("detected_at", "created_at", "opened_at", "first_seen"):
        if c in df.columns and open_mask is not None and int(open_mask.sum()) >= 3:
            age = (now - pd.to_datetime(df[c], utc=True, errors="coerce")[open_mask]).dt.days.dropna()
            buckets = [("under 30 days", int((age < 30).sum())), ("30–90 days", int(((age >= 30) & (age < 90)).sum())),
                       ("90–180 days", int(((age >= 90) & (age < 180)).sum())), ("over 180 days", int((age >= 180).sum()))]
            hl.append("Open by age: " + ", ".join(f"{n} {b}" for b, n in buckets if n))
            break
    for c in ("cvss_score", "risk_score", "score"):
        if c in df.columns:
            s = pd.to_numeric(df[c], errors="coerce").dropna()
            if len(s):
                hl.append(f"{c.replace('_', ' ').upper() if c == 'cvss_score' else c.replace('_', ' ').capitalize()}: max {s.max():g}, mean {s.mean():.1f}")
            break
    if "is_recurrence" in df.columns:
        rec = int(df["is_recurrence"].fillna(False).astype(bool).sum())
        if rec:
            hl.append(f"{rec} are recurrences of previously fixed issues")
    for c in ("cve_id", "component", "application_name", "rule_id"):
        if c in df.columns:
            vc = df[c].dropna().astype(str).value_counts()
            rep = vc[vc > 1]
            if len(rep):
                hl.append(f"Repeated {c.replace('_', ' ')}: " + ", ".join(f"{k} ×{v}" for k, v in rep.head(3).items()))
            break
    return {"highlights": hl, "breakdowns": breakdowns}


def execute(onto: OntologyService, ex: QueryExecutor, spec: dict[str, Any], *, policy: dict[str, Any], as_of: date | None,
            role: str | None = None) -> dict[str, Any]:
    q0 = len(ex.log)
    sel = _service(ex, data_service.select_records, spec, policy=policy, as_of=as_of, role=role)
    t = onto.entity(sel["entity"])
    sql, params, hops = sel["sql"], sel["params"], sel["hops"]
    seg_out, related, conds, extra = sel["segments"], sel["related"], sel["conditions"], sel["added_columns"]
    res_rows, columns, total, truncated, cap = sel["rows"], sel["columns"], sel["row_count"], sel["truncated"], sel["row_cap"]
    anchor = spec.get("anchor")
    plural = _plural(t.name)
    scope = ""
    if anchor:
        a_ent = onto.entity(anchor["entity"])
        uniq = list(dict.fromkeys(anchor["names"]))
        names = ", ".join(uniq[:3]) + (f" and {len(uniq) - 3} more" if len(uniq) > 3 else "")
        scope = f" for {a_ent.name.lower()} {names}" if a_ent.key != t.key else f" matching {names}"
        if anchor.get("label"):  # a follow-up's working set ("the 2 vulnerabilities from your previous answer")
            scope = f" related to {anchor['label']}" if a_ent.key != t.key else f" in {anchor['label']}"
    flt = "; ".join([f"{f['column'].replace('_', ' ')} = {', '.join(f['values'])}" for f in spec.get("filters") or []]
                    + [CONDITIONS[c][3] for c in conds])
    if seg_out:
        scope += (" on " if not scope else " and on ") + " and ".join(sg["label"] for sg in seg_out)
    title = f"{plural.capitalize()}{scope}" + (f" ({flt})" if flt else "")
    prof = profile(res_rows, columns, as_of=as_of, label=t.name.lower())
    scope: dict[str, list[str]] = {}  # distinct ids per column: what follow-up analyses are scoped to
    for c in columns:
        if c == t.primary_key or c.endswith("_id") or c in SCOPE_COLUMNS:
            vals = list(dict.fromkeys(str(r[c]) for r in res_rows if r.get(c) not in (None, "", "•••")))
            if 0 < len(vals) <= 500:
                scope[c] = vals
    path_text = " → ".join(f"{h['relationship']}" for h in hops)
    return {
        "type": "data_table", "kind": "records", "title": title, "entity": t.key, "entity_name": t.name,
        "anchor": {"entity": anchor["entity"], "ids": anchor["ids"][:50], "names": list(dict.fromkeys(anchor["names"]))[:20], "label": anchor.get("label")} if anchor else None,
        "filters": {f["column"]: f["values"] for f in spec.get("filters") or []}, "columns": columns, "segments": seg_out,
        "query": {"key": "ontology.records", "kind": "ontology_retrieval", "entity": t.key,
                  "relationships": [h["relationship"] for h in hops], "version": None}, "rows": res_rows[:PREVIEW_ROWS], "row_count": total,
        "returned": len(res_rows), "truncated": truncated, "row_cap": cap, "sql": sql, "hops": hops, "path": path_text,
        "data_sources": sorted({tb for q in ex.log[q0:] for tb in q.get("tables", [])}),
        "as_of": as_of.isoformat() if as_of else None, "profile": prof, "added_columns": extra, "conditions": conds, "scope": scope,
        "primary_key": t.primary_key, "record_ids": [str(r[t.primary_key]) for r in res_rows if r.get(t.primary_key) is not None][:2000],
        "export": {"sql": sql, "params": params, "entity": t.key, "related": related},
        "params": {k: (v[:25] + [f"… {len(v) - 25} more"] if isinstance(v, list) and len(v) > 25 else v) for k, v in params.items()},
        "presentation": {"type": "table"},
        "explanation": (f"Retrieved {plural} directly from {t.source_table}"
                        + (f", following the ontology relationship path {path_text} from the named {onto.entity(anchor['entity']).name.lower()}" if anchor and hops else "")
                        + "".join(f", restricted to the {sg['matched']} {sg['label']} ("
                                  + "; ".join(f"{w['column'].replace('_', ' ')} {'is ' + str(w['value']).lower() if w['op'] == 'bool' else '= ' + ', '.join(w['values'])}" for w in sg["where"])
                                  + ")" for sg in seg_out)
                        + (f", filtered on {flt}" if flt else "") + "."),
    }
