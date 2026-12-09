"""Read-only ontology exploration: how datasets relate, what words mean, which records a name refers to.

Behind the data service's ontology tools (MCP and internal REST). Everything here is filtered by the caller's effective
policy: a relationship, path, field or record of a dataset the role may not read is never shown. Nothing here writes:
ontology changes go through the admin Studio's draft, review and publish flow.

  relationships    the executable relationships between datasets, with meaning, cardinality and join keys
  paths            the ways two datasets connect (shortest first)
  resolve_terms    datasets, fields, glossary terms, metrics and named conditions a text mentions
  find_records     records a text names, by display name or id ("pro-db-0077" -> server SRV0077)
  related_records  records of one dataset linked to given records of another (a dataset query with `related` ids)
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.datasets import catalog
from secforce_shared.datasets import query as dq
from secforce_shared.datasets import selection
from secforce_shared.ontology.service import OntologyService
from secforce_shared.studio import glossary, registry

MAX_PATH_HOPS = 4
MAX_PATHS = 5


class ExploreError(ValueError):
    """The request does not fit; the message says why."""


def _visible(onto: OntologyService, policy: dict[str, Any], key: str | None, what: str = "dataset"):
    e = catalog.visible(onto, policy, key or "")
    if e is None:
        known = ", ".join(d["dataset"] for d in catalog.list_datasets(onto, policy))
        raise ExploreError(f"unknown {what} '{key}' (or this role may not read it); datasets: {known}")
    return e


def _rel(onto: OntologyService, r) -> dict[str, Any]:
    impl = onto.active_implementation(r)
    return {"relationship": r.key, "name": r.name, "source": r.source_entity, "target": r.target_entity,
            "description": r.description or None, "business_meaning": getattr(r, "business_meaning", None) or None,
            "cardinality": r.cardinality, "directionality": getattr(r, "directionality", None) or None, "domain": r.domain,
            "custom": bool(r.is_custom), "executable": impl is not None,
            "join": {"source_key": impl.source_key, "target_key": impl.target_key, "version": impl.version} if impl else None}


def relationships(onto: OntologyService, policy: dict[str, Any], dataset: str | None = None, relationship: str | None = None) -> dict[str, Any]:
    if dataset:
        _visible(onto, policy, dataset)
    out = []
    for r in onto.relationships(active_only=True):
        if not (catalog.visible(onto, policy, r.source_entity) and catalog.visible(onto, policy, r.target_entity)):
            continue
        if dataset and dataset not in (r.source_entity, r.target_entity):
            continue
        if relationship and relationship not in (r.key, str(r.id)):
            continue
        out.append(_rel(onto, r))
    if relationship and not out:
        raise ExploreError(f"no relationship '{relationship}' this role can see")
    out.sort(key=lambda x: (not x["executable"], x["source"], x["target"], x["name"]))
    return {"relationships": out, "count": len(out)}


def paths(onto: OntologyService, policy: dict[str, Any], source: str, target: str, max_hops: int = 3, limit: int = MAX_PATHS) -> dict[str, Any]:
    """Simple paths of executable relationships from source to target, shortest first, through datasets the role can read."""
    s, t = _visible(onto, policy, source), _visible(onto, policy, target)
    if s.key == t.key:
        raise ExploreError("source and target are the same dataset")
    max_hops = max(1, min(int(max_hops or 3), MAX_PATH_HOPS))
    edges = selection._graph(onto)
    found: list[list[tuple[Any, bool, str]]] = []

    def walk(node: str, path: list[tuple[Any, bool, str]], seen: set[str]) -> None:
        if len(path) >= max_hops:
            return
        for r, fwd, nxt in edges.get(node, []):
            if nxt in seen or not catalog.visible(onto, policy, nxt):
                continue
            step = path + [(r, fwd, nxt)]
            if nxt == t.key:
                found.append(step)
            else:
                walk(nxt, step, seen | {nxt})

    walk(s.key, [], {s.key})
    found.sort(key=lambda p: (len(p), [x[0].key for x in p]))
    out = []
    for p in found[:max(1, min(limit, 20))]:
        prev, steps = s.key, []
        for r, fwd, nxt in p:
            steps.append({"from": prev, "to": nxt, "relationship": r.key, "name": r.name, "direction": "forward" if fwd else "reverse",
                          "cardinality": r.cardinality, "business_meaning": getattr(r, "business_meaning", None) or r.description or None})
            prev = nxt
        out.append({"hops": len(steps), "datasets": [s.key] + [x["to"] for x in steps],
                    "reads": " → ".join([s.key] + [f"{x['name']} → {x['to']}" if x["direction"] == "forward" else f"(reverse {x['name']}) → {x['to']}"
                                                   for x in steps]),
                    "steps": steps})
    return {"source": s.key, "target": t.key, "max_hops": max_hops, "paths": out,
            "note": None if out else f"no executable path within {max_hops} hops"}


def resolve_terms(db: Session, onto: OntologyService, policy: dict[str, Any], text: str) -> dict[str, Any]:
    """What the words of a text refer to: datasets, fields, glossary terms, metrics and named conditions."""
    text = (text or "").strip()
    if not text:
        raise ExploreError("resolve_terms needs some text")
    ds = [{"dataset": m.key, "name": m.name, "domain": m.domain, "score": m.score, "matched_on": m.matched_on}
          for m in onto.resolve_terms(text, limit=10) if catalog.visible(onto, policy, m.key)]
    fields = []
    for e in onto.entities():
        if not catalog.visible(onto, policy, e.key):
            continue
        denied = catalog.denied_attributes(policy, e.key)
        for a in e.attributes:
            col = a.column_name or a.name
            if col in denied:
                continue
            phrases = [col.replace("_", " "), *(a.synonyms or [])]
            hit = [p for p in phrases if len(p) >= 4 and glossary._contains(text, p)]
            if hit:
                fields.append({"field": f"{e.key}.{col}", "dataset": e.key, "matched": max(hit, key=len), "description": a.description or None})
    fields.sort(key=lambda f: (-len(f["matched"]), f["field"]))
    terms = glossary.resolve_terms(db, text)
    metric_keys = [m for t in terms for m in t.get("related_metrics") or []]
    metrics = []
    for a in registry.published_all(db, "metric"):
        if a.key in metric_keys or glossary._contains(text, a.name) or glossary._contains(text, a.key.replace("_", " ")):
            metrics.append({"metric": a.key, "name": a.name, "unit": (a.spec or {}).get("unit"), "domain": a.domain,
                            "via": "glossary term" if a.key in metric_keys else "name"})
    q = text.lower()
    conds = []
    for k, (rx, need, _sql, label) in selection.CONDITIONS.items():
        if rx.search(q):
            applies = [e.key for e in onto.entities() if catalog.visible(onto, policy, e.key)
                       and set(need) <= {a.column_name or a.name for a in e.attributes}]
            conds.append({"condition": k, "description": label, "datasets": applies})
    return {"text": text, "datasets": ds, "fields": fields[:20], "glossary": terms, "metrics": metrics, "conditions": conds}


def find_records(onto: OntologyService, ex: QueryExecutor, policy: dict[str, Any], text: str, datasets: list[str] | None = None,
                 limit: int = 20) -> dict[str, Any]:
    """Records the text names by display name (whole phrase, 4+ characters) or by id."""
    text = (text or "").strip()
    if not text:
        raise ExploreError("find_records needs some text (a name or an id)")
    keys = datasets or [d["dataset"] for d in catalog.list_datasets(onto, policy)]
    cands: dict[str, int] = {}
    for k in keys:
        e = _visible(onto, policy, k)
        if e.display_attribute and e.display_attribute in catalog.denied_attributes(policy, e.key):
            continue  # its names are restricted: matching on them would reveal them
        cands[e.key] = 1
    anchors = selection.find_anchors(onto, ex, text, cands)
    out = []
    for a in anchors:
        e = onto.entity(a["entity"])
        matches = [{"id": i, "name": n} for i, n in zip(a["ids"], a["names"])][:max(1, min(limit, 100))]
        out.append({"dataset": e.key, "dataset_name": e.name, "primary_key": e.primary_key, "matches": matches,
                    "more": max(0, len(a["ids"]) - len(matches))})
    return {"text": text, "found": out, "note": None if out else "no record of these datasets is named in the text"}


def related_records(onto: OntologyService, ex: QueryExecutor, policy: dict[str, Any], request: dict[str, Any], *, as_of=None) -> dict[str, Any]:
    """Records of `target` linked to the records `ids` of `dataset`: a dataset query of the target with a `related` filter."""
    src, tgt = request.get("dataset"), request.get("target")
    ids = request.get("ids")
    if isinstance(ids, str):
        ids = [ids]
    if not ids:
        raise ExploreError("related_records needs `ids` of the starting records")
    s, t = _visible(onto, policy, src), _visible(onto, policy, tgt, "target dataset")
    if s.key == t.key:
        raise ExploreError("dataset and target are the same; query the dataset with `ids` instead")
    q = {k: v for k, v in request.items() if k not in ("dataset", "target", "ids")}
    q.update(dataset=t.key, related=[{"dataset": s.key, "ids": [str(i) for i in ids]}, *(q.get("related") or [])])
    try:
        out = dq.run(onto, ex, q, policy=policy, as_of=as_of)
    except dq.DatasetQueryError as e:
        raise ExploreError(str(e)) from None
    out["from"] = {"dataset": s.key, "ids": [str(i) for i in ids][:50]}
    return out
