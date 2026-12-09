"""The governed record selection: which records of an ontology entity a spec selects, as one parameterised SELECT.

Behind the agent's data requests and drill-downs (POST /v1/records/select, /anchors, /hops) and the dataset queries and
MCP tools (engine.query). Relationships are followed through their registered implementations, conditions are named
(CONDITIONS, from secforce_shared.ontology.graph) or typed (engine.ops), and the caller's effective policy is checked
before anything runs.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timezone
from typing import Any

from secforce_shared.data_access.executor import QueryExecutor
from secforce_mcp.engine.ops import compile_filter, field_type, needs_as_of
from secforce_shared.ontology.graph import (AS_OF_END, CONDITIONS, MAX_HOPS, MAX_IDS, _graph, _neighbourhood, _path,  # noqa: F401
                                            _plural)
from secforce_shared.ontology.service import OntologyService

log = logging.getLogger(__name__)

_ID_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-.:]*\d[A-Za-z0-9_\-.:]*|[A-Za-z]+[-_][A-Za-z0-9\-_]+")
SEVERITY_ORDER = "CASE lower(t.{c}) WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END"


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


def select(onto: OntologyService, ex: QueryExecutor, spec: dict[str, Any], *, policy: dict[str, Any], as_of: date | None) -> dict[str, Any]:
    """Compile a record selection into one parameterised SELECT over the target's table, checked against the policy.

    The spec (plain JSON, it lives in the checkpointed agent state):
      target      entity key
      anchor      {entity, ids, names, path}: records related to named instances, through ontology relationships
      segments    [{entity, where: [{column, op, value|values}], path, label}]: conditions on related entities
      filters     [{column, values}]: target column in values
      where       [{column, op, value}]: typed conditions on the target's own columns (engine.ops operators)
      conditions  named conditions (CONDITIONS)
      exclude_ids record ids kept out
    Following relationships hop by hop runs queries (ids of related records); the selection itself is not run here.
    Data requests and drill-downs (execute) and the dataset query interface (engine.query) read records through it.
    """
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
            else:  # a typed condition (dataset queries): any engine.ops operator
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


