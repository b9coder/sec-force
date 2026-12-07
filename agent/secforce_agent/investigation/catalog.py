"""What the governed knowledge offers for investigating a signal.

A signal is about a set of entities identified by an *entity key*: an ontology entity (`application`, `server`, `team`) or
an attribute of one (`vulnerability.component`). Published metrics say which of their filter parameters and dimensions
stand for which entity key (`entity:` in the metric definition), so the investigation can measure any signal's entities,
compare them with their peers and find related entities from the data, in any domain that publishes such metrics.
"""
from __future__ import annotations

import re
from typing import Any

from secforce_agent.metadata import meta
from secforce_shared.studio import registry
from secforce_shared.studio.metrics import parameters


def plural(word: str) -> str:
    w = word.strip()
    if not w or w.endswith("s"):
        return w
    if w.endswith("y") and w[-2:-1] not in "aeiou":
        return w[:-1] + "ies"
    return w + "s"


def _words(label: str) -> set[str]:
    base = re.sub(r"[^a-z0-9 ]", " ", (label or "").lower()).strip()
    base = re.sub(r"\s+", " ", base)
    return {base, plural(base)} if base else set()


def signal_entity(db, onto, sig: dict[str, Any]) -> dict[str, Any]:
    """The signal's entity key, the nouns users call it by, and its entities (ids and display names)."""
    cap = meta(db).capability(sig.get("capability_id")) if sig.get("capability_id") else None
    params = (getattr(cap, "parameters", None) or {}) if cap is not None else {}
    ent = params.get("entity") or sig.get("entity_type") or ""
    idc = params.get("id_column")
    oe = onto.entity(ent) if ent else None
    if sig.get("entity_key"):
        key = sig["entity_key"]
    elif idc and oe is not None and idc != oe.primary_key and not idc.endswith("_id"):
        key = f"{ent}.{idc}"
    else:
        key = ent
    ents = all_entities(sig, idc, ent)
    return {"key": key, **describe_key(onto, key),
            "ids": [str(e["id"]) for e in ents if e.get("id") is not None],
            "names": {str(e["id"]): (e.get("name") or str(e["id"])) for e in ents if e.get("id") is not None}}


def all_entities(sig: dict[str, Any], id_column: str | None = None, entity: str | None = None) -> list[dict[str, Any]]:
    """Every entity the signal is about. A capability may keep only its top entities in `affected_entities` while its
    count and evidence rows cover all of them ("18 applications", 6 listed); the rest are taken from the evidence rows."""
    ents = [dict(e) for e in sig.get("affected_entities") or []]
    n = sig.get("affected_count")
    ev = sig.get("evidence") or {}
    rows = ev.get("rows") or []
    if not rows or not n or len(ents) >= int(n) or len(rows) > int(n):  # rows beyond the count are a population, not the flagged set
        return ents
    cols = list(ev.get("columns") or rows[0].keys())
    ent = (entity or sig.get("entity_type") or "").split(".")[0]
    idc = next((c for c in (id_column, f"{ent}_id", "id") if c and c in cols), None) or next((c for c in cols if c.endswith("_id")), None)
    if idc is None:
        return ents
    namec = next((c for c in ("name", f"{ent}_name", "hostname", "title") if c in cols and c != idc), None)
    have = {str(e.get("id")) for e in ents}
    kind = (ents[0].get("type") if ents else None) or ent
    for r in rows:
        v = r.get(idc)
        if v is None or str(v) in have:
            continue
        have.add(str(v))
        ents.append({"id": v, "name": r.get(namec) if namec else str(v), "type": kind,
                     "metrics": {k: x for k, x in r.items() if k not in (idc, namec) and isinstance(x, (int, float)) and not isinstance(x, bool)}})
    return ents


def describe_key(onto, key: str) -> dict[str, Any]:
    """Label and the nouns (singular and plural, synonyms) for an entity key."""
    if not key:
        return {"label": "entity", "nouns": set()}
    if "." in key:
        attr = key.split(".", 1)[1]
        label = attr.replace("_", " ")
        return {"label": label, "nouns": _words(label)}
    oe = onto.entity(key)
    label = (oe.name if oe is not None else key.replace("_", " ")).lower()
    nouns = _words(label)
    for syn in (getattr(oe, "synonyms", None) or []) if oe is not None else []:
        nouns |= _words(syn)
    if " " in label:  # "application owner" is also called "owner"
        nouns |= _words(label.split()[-1])
    return {"label": label, "nouns": {n for n in nouns if len(n) > 2}}


def metric_catalog(db, domain: str | None) -> list[dict[str, Any]]:
    """Published metrics of the domain with the entity keys their filters and dimensions stand for."""
    out = []
    for a in registry.published_all(db, "metric"):
        if domain and a.domain and a.domain != domain:
            continue
        spec = a.spec or {}
        if (spec.get("source") or {}).get("type") not in (None, "sql") and not (spec.get("source") or {}).get("outputs"):
            continue
        params = {p["entity"]: name for name, p in parameters(spec).items() if p.get("entity")}
        dims = {d["entity"]: name for name, d in (spec.get("dimensions") or {}).items() if isinstance(d, dict) and d.get("entity")}
        labels = {name: (d.get("label") or name) for name, d in (spec.get("dimensions") or {}).items() if isinstance(d, dict)}
        out.append({"key": a.key, "version": a.version, "name": a.name, "spec": spec, "domain": a.domain, "params": params, "dims": dims,
                    "dim_labels": labels, "higher_is_better": bool(spec.get("higher_is_better", True)), "unit": spec.get("unit"),
                    "format": spec.get("format"), "time_mode": spec.get("time_mode"), "outputs": spec.get("outputs"),
                    "raw": bool((spec.get("raw") or {}).get("columns")), "where": spec.get("where") or ""})
    return out


def measurable(catalog: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """Metrics that can be filtered to the entity key's members and broken down per member."""
    return [m for m in catalog if key in m["params"] and key in m["dims"] and (not m["outputs"] or "breakdown" in m["outputs"])]


def entity_keys(onto, catalog: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every entity key some metric can break down by, with its nouns: the targets a follow-up can pivot to."""
    keys: dict[str, dict[str, Any]] = {}
    for m in catalog:
        for k, dim in m["dims"].items():
            if k not in keys:
                d = describe_key(onto, k)
                d["nouns"] |= _words(m["dim_labels"].get(dim, ""))
                keys[k] = d
    return keys


def attribute_dimensions(catalog: list[dict[str, Any]]) -> dict[str, str]:
    """Dimensions that are plain attributes (severity, category, environment): label words -> dimension name."""
    out: dict[str, str] = {}
    for m in catalog:
        ent_dims = set(m["dims"].values())
        for name, label in m["dim_labels"].items():
            if name in ent_dims:
                continue
            for w in _words(label) | _words(name.replace("_", " ")):
                out.setdefault(w, name)
    return out


def names_for(onto, ex, key: str, ids: list[str]) -> dict[str, str]:
    """Display names of entities, read from the entity's own table (governed query); attributes are their own names."""
    ids = [str(i) for i in ids if i is not None]
    if not ids or "." in key:
        return {i: i for i in ids}
    oe = onto.entity(key)
    if oe is None or not oe.display_attribute:
        return {i: i for i in ids}
    col = next((a.column_name for a in oe.attributes if a.name == oe.display_attribute), oe.display_attribute)
    try:
        rows = ex.run(f"SELECT t.{oe.primary_key} AS id, t.{col} AS name FROM {oe.source_table} t WHERE t.{oe.primary_key} = ANY(:ids)",
                      {"ids": ids}, purpose=f"Resolve {oe.name.lower()} names", max_rows=len(ids) + 5).rows
    except Exception:
        return {i: i for i in ids}
    found = {str(r["id"]): str(r["name"]) for r in rows}
    return {i: found.get(i, i) for i in ids}
