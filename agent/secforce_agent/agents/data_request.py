"""Data requests: "show me / list / export the <records> [of|on|for <named thing>]".

The analytical pipeline answers questions with signals; a data request also wants the records themselves. This module
turns such a question into a governed record retrieval over the ontology, with no free-form SQL:

  1. target   the entity whose records are wanted (the earliest entity the question mentions: "vulns" -> vulnerability)
  2. anchor   a named instance the records must relate to ("pro-db-0077" -> server SRV0077), found by matching the question
              against the display names / ids of entities within a few relationship hops of the target
  3. path     the shortest chain of executable ontology relationships from the anchor to the target, executed hop by hop
              through each relationship's registered implementation (validated, allowlisted, read-only)
  4. filters  low-cardinality attribute values the question names ("critical", "open", "production")
  5. records  one SELECT over the target's table (plus display names of the entities it references), executed by the
              governed executor under the effective policy (row cap, denied attributes masked)
  6. profile  a deterministic summary of the returned records (breakdowns, open/overdue, age, scores), shown with them

The result is a `data_table` analysis view with an `export` spec: the server re-runs exactly that SQL and those bound
parameters for a CSV download (app.api.exports), so a download always matches what the agent retrieved.
"""
from __future__ import annotations

import logging
import re
from collections import deque
from datetime import date, datetime, timezone
from typing import Any

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.ontology.service import OntologyService

log = logging.getLogger(__name__)

EXTRACT = re.compile(r"\b(list|listing|export|download|extract|csv|excel|spreadsheet|records?|rows|raw data|data for|dump|enumerate|"
                     r"(show|give|get|fetch|pull|display)( me)?( a| the)?( full| complete)?( list of| all( the)?| every| each)?|"
                     r"(find|see|view)( me)? (a list of|all|every|the list))\b")
AGGREGATE = re.compile(r"\b(most|least|longest|shortest|fastest|slowest|highest|lowest|best|worst|top \d+|how many|count of|number of|average|mean|median|per|trend|over time|compare|rank|breakdown|"
                       r"distribution|by (team|owner|severity|business unit|month|week|quarter))\b")
EXPLICIT = re.compile(r"\b(list|export|download|extract|csv|excel|spreadsheet|records|raw data|dump|all (the )?\w+ (for|on|of|in|associated|linked|related))\b")
MAX_HOPS = 3
MAX_IDS = 5000
PREVIEW_ROWS = 200
MAX_FILTER_COLUMNS = 6
MAX_DISTINCT = 12
SEVERITY_ORDER = "CASE lower(t.{c}) WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END"
AS_OF_END = "(CAST(:as_of AS date) + 1 - INTERVAL '1 second')"
# conditions the question can name that are not a single column value
CONDITIONS = {
    "overdue": (re.compile(r"\b(overdue|past (their |the )?(due|sla)( date)?|sla breach(es|ed)?|breach(ed|ing)? (the |their )?sla|late)\b"),
                ("sla_due_at", "remediated_at"), "t.sla_due_at < CAST(:as_of AS date) AND t.remediated_at IS NULL", "past due"),
    "recurring": (re.compile(r"\b(recurr(ing|ence|ences|ent)|re-?opened|came back|reintroduced)\b"), ("is_recurrence",),
                  "t.is_recurrence IS TRUE", "recurring"),
    # windows and states the application risk model counts (agents/drill.py opens its numbers with these); the model's "now"
    # is the last second of the as-of day, so the bounds here are the same instants
    "past_sla": (re.compile(r"(?!x)x"), ("sla_due_at",), f"t.sla_due_at < {AS_OF_END}", "past their SLA"),
    "aged_90": (re.compile(r"\b((open|older|aged?|outstanding) (for )?(more than|over|longer than|>) ?90 days|older than 90 days|over 90 days old)\b"),
                ("detected_at",), f"t.detected_at <= {AS_OF_END} - INTERVAL '91 days'", "open more than 90 days"),
    "found_180d": (re.compile(r"\b(found|detected|discovered|opened) (in|during|over) the (last|past) 180 days\b"), ("detected_at",),
                   f"t.detected_at >= {AS_OF_END} - INTERVAL '180 days'", "found in the last 180 days"),
    "found_365d": (re.compile(r"\b(found|detected|discovered|opened) (in|during|over) the (last|past) (365 days|year|12 months)\b"), ("detected_at",),
                   f"t.detected_at >= {AS_OF_END} - INTERVAL '365 days'", "found in the last year"),
    "remediated_180d": (re.compile(r"\b(remediated|fixed|closed|resolved) (in|during|over) the (last|past) 180 days\b"), ("remediated_at",),
                        f"t.remediated_at >= {AS_OF_END} - INTERVAL '180 days'", "remediated in the last 180 days"),
    "breached_sla": (re.compile(r"\b(breached (their |the )?sla|sla breaches)\b"), ("sla_due_at", "remediated_at", "status"),
                     f"((t.remediated_at IS NOT NULL AND t.remediated_at > t.sla_due_at) OR (t.status = 'open' AND t.sla_due_at < {AS_OF_END}))",
                     "breached their SLA"),
}
SCOPE_COLUMNS = ("component", "category", "cve_id", "scanner", "business_unit", "industry")
_ID_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-.:]*\d[A-Za-z0-9_\-.:]*|[A-Za-z]+[-_][A-Za-z0-9\-_]+")


def wants_records(question: str, category: str | None, has_approved_query: bool) -> bool:
    """Does the question ask for the records themselves (alone or before analysis)?"""
    q = (question or "").lower()
    if category in ("diagnostic", "discovery", "unsupported") or has_approved_query:
        return bool(EXPLICIT.search(q)) and category not in ("unsupported",) and not has_approved_query
    if EXPLICIT.search(q):
        return True
    if re.match(r"\s*(which|what|why|how|who|when|where|is|are|does|do|has|have|can)\b", q):  # analytical questions, not record requests
        return False
    return bool(EXTRACT.search(q)) and not AGGREGATE.search(q)


# ----------------------------------------------------------------------------- planning
def _graph(onto: OntologyService) -> dict[str, list[tuple[Any, bool, str]]]:
    edges: dict[str, list[tuple[Any, bool, str]]] = {}
    for r in onto.relationships(active_only=True):
        if not onto.active_implementation(r):
            continue
        edges.setdefault(r.source_entity, []).append((r, True, r.target_entity))
        edges.setdefault(r.target_entity, []).append((r, False, r.source_entity))
    return edges


def _path(edges: dict[str, list[tuple[Any, bool, str]]], start: str, goal: str) -> list[tuple[Any, bool]] | None:
    if start == goal:
        return []
    q: deque[tuple[str, list]] = deque([(start, [])])
    seen = {start}
    while q:
        node, path = q.popleft()
        if len(path) >= MAX_HOPS:
            continue
        for r, fwd, nxt in edges.get(node, []):
            if nxt in seen:
                continue
            new = path + [(r, fwd)]
            if nxt == goal:
                return new
            seen.add(nxt)
            q.append((nxt, new))
    return None


def _neighbourhood(edges: dict[str, list[tuple[Any, bool, str]]], target: str) -> dict[str, int]:
    dist = {target: 0}
    q = deque([target])
    while q:
        n = q.popleft()
        if dist[n] >= MAX_HOPS:
            continue
        for _r, _f, nxt in edges.get(n, []):
            if nxt not in dist:
                dist[nxt] = dist[n] + 1
                q.append(nxt)
    return dist


def find_anchors(onto: OntologyService, ex: QueryExecutor, question: str, candidates: dict[str, int]) -> list[dict[str, Any]]:
    """Named instances in the question: an entity's display value (or id) that appears in the text as a whole phrase."""
    ql = question.lower()
    tokens = sorted({t.lower().strip(".:") for t in _ID_TOKEN.findall(question)})
    parts = []
    for i, key in enumerate(candidates):
        e = onto.entity(key)
        if not e or not e.display_attribute:
            continue
        disp, pk, tbl, x = e.display_attribute, e.primary_key, e.source_table, f"x{i}"  # unique aliases: the validator maps aliases globally
        cond = f"(length(CAST({x}.{disp} AS text)) >= 4 AND position(lower(CAST({x}.{disp} AS text)) in :q) > 0)"
        if tokens:
            cond += f" OR lower(CAST({x}.{pk} AS text)) = ANY(:tokens)"
        parts.append(f"SELECT '{key}' AS entity, CAST({x}.{pk} AS text) AS id, CAST({x}.{disp} AS text) AS name FROM {tbl} {x} WHERE {cond}")
    if not parts:
        return []
    sql = "\nUNION ALL\n".join(parts)
    try:
        rows = ex.run(sql, {"q": ql, "tokens": tokens}, purpose="Find named records mentioned in the question", max_rows=500).rows
    except Exception as e:  # pragma: no cover - logged by the executor
        log.warning("anchor lookup failed: %s", e)
        return []
    found: dict[str, dict[str, Any]] = {}
    for r in rows:
        name = (r["name"] or "").strip()
        by_id = (r["id"] or "").lower() in tokens
        by_name = bool(name) and re.search(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z0-9])", ql) is not None
        if not (by_id or by_name):
            continue
        a = found.setdefault(r["entity"], {"entity": r["entity"], "ids": [], "names": [], "match_len": 0})
        if r["id"] not in a["ids"]:
            a["ids"].append(r["id"])
            a["names"].append(name or r["id"])
            a["match_len"] = max(a["match_len"], len(name) if by_name else len(r["id"]))
    # one anchor per mention: the longest match wins ("Policy Engine" over "Policy"), then the closest entity
    out = sorted(found.values(), key=lambda a: (-a["match_len"], candidates.get(a["entity"], 9)))
    return out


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
def _plural(name: str) -> str:
    n = name.lower()
    return n[:-1] + "ies" if n.endswith("y") and not n.endswith(("ay", "ey", "oy")) else n + ("es" if n.endswith(("s", "x")) else "s")


def _hop_ids(onto: OntologyService, ex: QueryExecutor, path: list[dict[str, Any]], ids: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    hops = []
    for step in path:
        rel, fwd = onto.relationship(step["relationship"]), bool(step["forward"])
        if rel is None:
            raise LookupError(f"relationship {step['relationship']} is no longer registered")
        impl = onto.active_implementation(rel)
        res = onto.execute_relationship(ex, rel.key, source_ids=ids if fwd else None, target_ids=None if fwd else ids, limit=MAX_IDS * 4,
                                        purpose=f"Follow {rel.source_entity} {rel.name} {rel.target_entity}")
        col = impl.target_key if fwd else impl.source_key
        ids = list(dict.fromkeys(str(r[col]) for r in res["rows"] if r.get(col) is not None))[:MAX_IDS]
        hops.append({"relationship": rel.key, "direction": "forward" if fwd else "reverse", "rows": res["row_count"], "ids": len(ids),
                     "implementation_version": impl.version})
        if not ids:
            break
    return ids, hops


def related_ids(onto: OntologyService, ex: QueryExecutor, anchor: dict[str, Any], entity_key: str, limit: int = 25) -> list[str]:
    """Ids of `entity_key` instances related to the anchor (e.g. the applications on a named server), for scoping analyses."""
    if anchor["entity"] == entity_key:
        return list(anchor["ids"])[:limit]
    p = _path(_graph(onto), anchor["entity"], entity_key)
    if not p:
        return []
    ids, _ = _hop_ids(onto, ex, [{"relationship": r.key, "forward": f} for r, f in p], list(anchor["ids"]))
    return ids[:limit]


def build_sql(onto: OntologyService, ex: QueryExecutor, target_key: str, *, anchored: bool, filters: list[dict[str, Any]],
              conds: list[str] | None = None, extra_where: list[str] | None = None) -> tuple[str, list[str]]:
    """SELECT over the target table, with display names of referenced entities, the anchor id filter and value filters."""
    t = onto.entity(target_key)
    cols = {a.column_name or a.name for a in t.attributes}
    select, joins, extra = ["t.*"], [], []
    by_pk = {e.primary_key: e for e in onto.entities() if e.key != t.key and e.display_attribute and e.display_attribute != e.primary_key}
    n = 0
    for c in sorted(cols):
        e = by_pk.get(c)
        if not e or c == t.primary_key or n >= 3:
            continue
        n += 1
        alias = f"j{n}"
        name = f"{e.key}_{e.display_attribute}"
        if name in cols:
            continue
        joins.append(f"LEFT JOIN {e.source_table} {alias} ON {alias}.{e.primary_key} = t.{c}")
        select.append(f"{alias}.{e.display_attribute} AS {name}")
        extra.append(name)
    where = []
    if anchored:
        where.append(f"CAST(t.{t.primary_key} AS text) = ANY(:ids)")
    for f in filters:
        where.append(f"CAST(t.{f['column']} AS text) = ANY(:f_{f['column']})")
    for c in conds or []:
        if c in CONDITIONS and set(CONDITIONS[c][1]) <= cols:
            where.append(f"({CONDITIONS[c][2]})")
    where += extra_where or []
    order = []
    if "severity" in cols:
        order.append(SEVERITY_ORDER.format(c="severity"))
    ts = next((c for c in ("detected_at", "created_at", "opened_at", "first_seen", "occurred_at", "assessed_at", "start_date") if c in cols), None)
    if ts:
        order.append(f"t.{ts} DESC NULLS LAST")
    order.append(f"t.{t.primary_key}")
    sql = (f"SELECT {', '.join(select)}\nFROM {t.source_table} t" + ("".join(f"\n{j}" for j in joins))
           + (f"\nWHERE {' AND '.join(where)}" if where else "") + f"\nORDER BY {', '.join(order)}")
    return sql, extra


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


def select(onto: OntologyService, ex: QueryExecutor, spec: dict[str, Any], *, policy: dict[str, Any], as_of: date | None) -> dict[str, Any]:
    """Compile a record selection into one parameterised SELECT over the target's table, checked against the policy.

    The spec (plain JSON, it lives in the checkpointed agent state):
      target      entity key
      anchor      {entity, ids, names, path}: records related to named instances, through ontology relationships
      segments    [{entity, where: [{column, op, value|values}], path, label}]: conditions on related entities
      filters     [{column, values}]: target column in values
      where       [{column, op, value}]: typed conditions on the target's own columns (datasets.ops operators)
      conditions  named conditions (CONDITIONS)
      exclude_ids record ids kept out
    Following relationships hop by hop runs queries (ids of related records); the selection itself is not run here.
    Data requests and drill-downs (execute) and the dataset query interface (datasets.query) read records through it.
    """
    from secforce_agent.datasets.ops import compile_filter, field_type, needs_as_of

    t = onto.entity(spec["target"])
    if t is None:
        raise LookupError(f"unknown entity '{spec['target']}'")
    denied_entities = set(policy.get("denied_entities") or [])
    if t.key in denied_entities:
        raise PermissionError(f"policy denies access to {t.name} records")
    SENS = ["public", "internal", "confidential", "restricted"]
    if SENS.index(t.sensitivity or "internal") > SENS.index(policy.get("max_sensitivity") or "restricted"):
        raise PermissionError(f"{t.name} records are classified '{t.sensitivity}', above what this role may read")
    anchor = spec.get("anchor")
    q0 = len(ex.log)
    params: dict[str, Any] = {}
    hops: list[dict[str, Any]] = []
    ids: list[str] | None = None
    seg_where: list[str] = []
    cols_t = {a.column_name or a.name for a in t.attributes}
    if anchor:
        a_ent = onto.entity(anchor["entity"])
        if a_ent and a_ent.key != t.key and a_ent.primary_key in cols_t and len(anchor["path"]) == 1:
            # the target references the named thing directly: filter on its id ("t.server_id = ANY(['SRV0077'])"), readable in the SQL
            seg_where.append(f"CAST(t.{a_ent.primary_key} AS text) = ANY(:anchor_ids)")
            params["anchor_ids"] = list(anchor["ids"])
            hops.append({"relationship": anchor["path"][0]["relationship"], "direction": "direct reference", "ids": len(anchor["ids"])})
        else:
            ids, hops = _hop_ids(onto, ex, anchor["path"], list(anchor["ids"]))
    # how the set constrains the entities it references directly; analyses of the set restrict those tables too
    related: list[dict[str, Any]] = []
    if "anchor_ids" in params:
        related.append({"entity": a_ent.key, "table": a_ent.source_table, "primary_key": a_ent.primary_key,
                        "sql": f"SELECT r.{a_ent.primary_key} FROM {a_ent.source_table} r WHERE CAST(r.{a_ent.primary_key} AS text) = ANY(:anchor_ids)",
                        "params": {"anchor_ids": params["anchor_ids"]}})
    seg_out = []
    for i, sg in enumerate(spec.get("segments") or []):
        se = onto.entity(sg["entity"])
        if se is None or se.key in denied_entities:
            raise PermissionError(f"policy denies filtering on {sg['entity']}")
        conds_s, sp = [], {}
        types_s = {a.column_name or a.name: field_type(a.data_type) for a in se.attributes}
        for j, w in enumerate(sg["where"]):
            if w["op"] == "bool":
                conds_s.append(f"s{i}.{w['column']} IS {'TRUE' if w['value'] else 'NOT TRUE'}")
            elif w["op"] == "in" and "values" in w:
                conds_s.append(f"CAST(s{i}.{w['column']} AS text) = ANY(:s{i}_{w['column']})")
                sp[f"s{i}_{w['column']}"] = w["values"]
            else:  # a typed condition (dataset queries): any datasets.ops operator
                if w["column"] not in types_s:
                    raise LookupError(f"{se.name} has no attribute '{w['column']}'")
                c, cp = compile_filter(f"s{i}.{w['column']}", types_s[w["column"]], w["column"], w["op"], w.get("value"), f"s{i}_{j}")
                conds_s.append(c)
                sp.update(cp)
                if needs_as_of(w["op"]):
                    sp["as_of"] = (as_of or datetime.now(timezone.utc).date()).isoformat()
        sub = f"SELECT s{i}.{se.primary_key} FROM {se.source_table} s{i} WHERE {' AND '.join(conds_s)}"
        if se.primary_key in cols_t and se.key != t.key:
            # direct reference: the condition goes into the query itself, so the SQL states exactly what was selected
            seg_where.append(f"t.{se.primary_key} IN ({sub})")
            params.update(sp)
            cnt = ex.run(f"SELECT COUNT(*) AS n FROM {se.source_table} s{i} WHERE {' AND '.join(conds_s)}", sp, purpose=f"Count the {sg['label']}", max_rows=1)
            seg_out.append({**sg, "matched": int(cnt.rows[0]["n"]), "sql": sub})
            related.append({"entity": se.key, "table": se.source_table, "primary_key": se.primary_key, "sql": sub, "params": sp})
        else:  # reached through other entities: follow the ontology relationships
            res = ex.run(f"SELECT CAST(s{i}.{se.primary_key} AS text) AS id FROM {se.source_table} s{i} WHERE {' AND '.join(conds_s)}", sp,
                         purpose=f"Find the {sg['label']}", max_rows=MAX_IDS)
            sids = [r["id"] for r in res.rows]
            seg_out.append({**sg, "matched": len(sids), "sql": sub})
            tids, h = _hop_ids(onto, ex, sg["path"], sids) if sids else ([], [])
            hops += h
            ids = tids if ids is None else [x for x in ids if x in set(tids)]
    if ids is not None:
        params["ids"] = ids
    for f in spec.get("filters") or []:
        params[f"f_{f['column']}"] = f["values"]
    conds = [c for c in spec.get("conditions") or [] if c in CONDITIONS]
    if any(":as_of" in CONDITIONS[c][2] for c in conds):
        params["as_of"] = (as_of or datetime.now(timezone.utc).date()).isoformat()
    if spec.get("exclude_ids"):  # records a published security-context exception keeps out of the counted figure
        seg_where.append(f"CAST(t.{t.primary_key} AS text) <> ALL(:exclude_ids)")
        params["exclude_ids"] = list(spec["exclude_ids"])
    types_t = {a.column_name or a.name: field_type(a.data_type) for a in t.attributes}
    for j, w in enumerate(spec.get("where") or []):
        if w["column"] not in types_t:
            raise LookupError(f"{t.name} has no attribute '{w['column']}'")
        c, cp = compile_filter(f"t.{w['column']}", types_t[w["column"]], w["column"], w["op"], w.get("value"), f"w{j}")
        seg_where.append(c)
        params.update(cp)
        if needs_as_of(w["op"]):
            params["as_of"] = (as_of or datetime.now(timezone.utc).date()).isoformat()
    sql, extra = build_sql(onto, ex, t.key, anchored=ids is not None, filters=spec.get("filters") or [], conds=conds, extra_where=seg_where)
    return {"entity": t, "sql": sql, "params": params, "ids": ids, "hops": hops, "segments": seg_out, "related": related,
            "conditions": conds, "added_columns": extra, "empty": ids is not None and not ids, "first_query": q0}


def execute(onto: OntologyService, ex: QueryExecutor, spec: dict[str, Any], *, policy: dict[str, Any], as_of: date | None) -> dict[str, Any]:
    sel = select(onto, ex, spec, policy=policy, as_of=as_of)
    t, sql, params, ids, hops = sel["entity"], sel["sql"], sel["params"], sel["ids"], sel["hops"]
    seg_out, related, conds, extra, q0 = sel["segments"], sel["related"], sel["conditions"], sel["added_columns"], sel["first_query"]
    anchor = spec.get("anchor")
    cap = int(policy.get("max_rows") or 5000)
    if ids is not None and not params["ids"]:
        res_rows, columns, total, truncated = [], [], 0, False
    else:
        res = ex.run(sql, params, purpose=f"Retrieve the requested {t.name} records", max_rows=cap)
        res_rows, columns, total, truncated = res.rows, res.columns, res.row_count, res.truncated
        if truncated:
            cnt = ex.run(f"SELECT COUNT(*) AS n FROM (\n{sql}\n) AS q", params, purpose=f"Count the requested {t.name} records", max_rows=1)
            total = int(cnt.rows[0]["n"])
    denied_cols = {a.split(".", 1)[1] for a in policy.get("denied_attributes") or [] if "." in a}
    if denied_cols:
        res_rows = [{k: ("•••" if k in denied_cols else v) for k, v in r.items()} for r in res_rows]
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
