"""Ontology services: entity resolution, relationship discovery and relationship execution.

The relationship execution layer:
  1. resolves the semantic relationship definition,
  2. retrieves its active physical implementation (stored separately),
  3. validates the query (read-only, allowlisted tables/columns),
  4. executes it via the configured data provider,
  5. returns structured results.
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from secforce_shared.data_access.executor import QueryExecutor
from secforce_shared.metadata import source_of
from secforce_shared.models import OntologyEntity, OntologyRelationship, RelationshipImplementation


class RelationshipError(RuntimeError):
    pass


def entity_to_dict(e: OntologyEntity, with_attributes: bool = True) -> dict[str, Any]:
    d = {
        "id": e.id, "key": e.key, "name": e.name, "domain": e.domain, "secondary_domains": e.secondary_domains or [],
        "description": e.description, "business_definition": e.business_definition, "synonyms": e.synonyms or [],
        "provider": e.provider, "source_table": e.source_table, "primary_key": e.primary_key,
        "display_attribute": e.display_attribute, "is_custom": e.is_custom,
        "sensitivity": e.sensitivity, "source_systems": e.source_systems or [], "data_quality": e.data_quality or {}, "owner": e.owner,
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "updated_at": e.updated_at.isoformat() if e.updated_at else None,
    }
    if with_attributes:
        d["attributes"] = [
            {"id": a.id, "name": a.name, "column_name": a.column_name, "data_type": a.data_type, "description": a.description,
             "synonyms": a.synonyms or [], "is_important": a.is_important, "is_primary_key": a.is_primary_key, "position": a.position}
            for a in e.attributes
        ]
    return d


def impl_to_dict(i: RelationshipImplementation) -> dict[str, Any]:
    return {"id": i.id, "provider": i.provider, "implementation_type": i.implementation_type, "query_template": i.query_template,
            "source_key": i.source_key, "target_key": i.target_key, "join_keys": i.join_keys or [], "version": i.version,
            "active": i.active, "updated_at": i.updated_at.isoformat() if i.updated_at else None}


def relationship_to_dict(r: OntologyRelationship) -> dict[str, Any]:
    impls = [impl_to_dict(i) for i in r.implementations]
    active_impl = next((i for i in impls if i["active"]), None)
    return {"id": r.id, "key": r.key, "name": r.name, "source_entity": r.source_entity, "target_entity": r.target_entity,
            "description": r.description, "cardinality": r.cardinality, "domain": r.domain, "active": r.active,
            "is_custom": r.is_custom, "implementation": active_impl, "implementations": impls,
            "business_meaning": r.business_meaning, "directionality": r.directionality, "retrieval_strategy": r.retrieval_strategy,
            "validation_rules": r.validation_rules or [],
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


def relationship_key(source: str, name: str, target: str) -> str:
    return f"{source}.{name}.{target}".lower()


_WORD = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall((text or "").lower())


def _stem(w: str) -> str:
    for suf in ("ies", "es", "s"):
        if w.endswith(suf) and len(w) > len(suf) + 2:
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


@dataclass
class EntityMatch:
    key: str
    name: str
    domain: str
    score: float
    matched_on: str


class OntologyService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self._entities: list[OntologyEntity] | None = None
        self._rels: list[OntologyRelationship] | None = None

    # ------------------------------------------------------------------ loading
    def entities(self) -> list[OntologyEntity]:
        if self._entities is None and (src := source_of(self.db)) is not None:
            self._entities = list(src.ontology_entities())
        if self._entities is None:
            self._entities = list(self.db.scalars(select(OntologyEntity).options(selectinload(OntologyEntity.attributes))
                                                  .order_by(OntologyEntity.domain, OntologyEntity.name)).all())
        return self._entities

    def relationships(self, active_only: bool = False) -> list[OntologyRelationship]:
        if self._rels is None and (src := source_of(self.db)) is not None:
            self._rels = list(src.ontology_relationships())
        if self._rels is None:
            self._rels = list(self.db.scalars(select(OntologyRelationship).options(selectinload(OntologyRelationship.implementations))
                                              .order_by(OntologyRelationship.domain, OntologyRelationship.name)).all())
        return [r for r in self._rels if r.active] if active_only else self._rels

    def entity(self, key: str) -> OntologyEntity | None:
        return next((e for e in self.entities() if e.key == key), None)

    def relationship(self, key_or_id: str | int) -> OntologyRelationship | None:
        for r in self.relationships():
            if r.key == key_or_id or r.id == key_or_id or str(r.id) == str(key_or_id):
                return r
        return None

    # ------------------------------------------------------------------ resolution
    def resolve_terms(self, text: str, domains: list[str] | None = None, limit: int = 8) -> list[EntityMatch]:
        """Match free text against entity names, synonyms and important attribute synonyms."""
        toks = [_stem(t) for t in _tokens(text)]
        joined = " " + " ".join(toks) + " "
        matches: dict[str, EntityMatch] = {}
        for e in self.entities():
            best, how = 0.0, ""
            candidates = [(e.name, 1.0, "name")] + [(s, 0.85, "synonym") for s in (e.synonyms or [])]
            for a in e.attributes:
                if a.is_important:
                    candidates += [(s, 0.45, f"attribute {a.name}") for s in (a.synonyms or [])]
            for phrase, weight, label in candidates:
                ptoks = [_stem(t) for t in _tokens(phrase)]
                if not ptoks:
                    continue
                if f" {' '.join(ptoks)} " in joined:
                    score = weight * (1 + 0.15 * (len(ptoks) - 1))
                    if score > best:
                        best, how = score, f"{label}: '{phrase}'"
            if best > 0:
                if domains and e.domain not in domains and not set(domains) & set(e.secondary_domains or []):
                    best *= 0.6
                matches[e.key] = EntityMatch(e.key, e.name, e.domain, round(best, 3), how)
        return sorted(matches.values(), key=lambda m: -m.score)[:limit]

    def resolve_subject(self, text: str) -> EntityMatch | None:
        """The entity the question is about: the earliest entity mention (by name or synonym) in the text.

        "Are there security incidents connected to vulnerable servers?" -> security_incident, not server.
        Ties at the same position go to the longer phrase.
        """
        toks = [_stem(t) for t in _tokens(text)]
        best: tuple[int, int] | None = None
        found: EntityMatch | None = None
        for e in self.entities():
            for phrase in [e.name] + list(e.synonyms or []):
                ptoks = [_stem(t) for t in _tokens(phrase)]
                n = len(ptoks)
                if not n:
                    continue
                for i in range(len(toks) - n + 1):
                    if toks[i:i + n] == ptoks:
                        rank = (i, -n)
                        if best is None or rank < best:
                            best, found = rank, EntityMatch(e.key, e.name, e.domain, 1.0, f"subject: '{phrase}'")
                        break
        return found

    def relationships_among(self, entity_keys: list[str], include_neighbors: bool = True) -> list[OntologyRelationship]:
        keys = set(entity_keys)
        out = []
        for r in self.relationships(active_only=True):
            inside = r.source_entity in keys and r.target_entity in keys
            touching = r.source_entity in keys or r.target_entity in keys
            if inside or (include_neighbors and touching):
                out.append(r)
        return out

    def active_implementation(self, rel: OntologyRelationship) -> RelationshipImplementation | None:
        return next((i for i in rel.implementations if i.active), None)

    def find_paths(self, start: str, max_hops: int = 3, cross_domain_only: bool = True) -> list[list[tuple[OntologyRelationship, bool]]]:
        """BFS over executable relationships (undirected). Returns paths of (relationship, forward?) to entities in other domains."""
        ent = self.entity(start)
        if not ent:
            return []
        edges: dict[str, list[tuple[OntologyRelationship, bool, str]]] = {}
        for r in self.relationships(active_only=True):
            if not self.active_implementation(r):
                continue
            edges.setdefault(r.source_entity, []).append((r, True, r.target_entity))
            edges.setdefault(r.target_entity, []).append((r, False, r.source_entity))
        paths = []
        q: deque[tuple[str, list]] = deque([(start, [])])
        seen = {start}
        while q:
            node, path = q.popleft()
            if len(path) >= max_hops:
                continue
            for r, fwd, nxt in edges.get(node, []):
                if nxt in seen:
                    continue
                seen.add(nxt)
                new = path + [(r, fwd)]
                target = self.entity(nxt)
                if target and (not cross_domain_only or target.domain != ent.domain):
                    paths.append(new)
                q.append((nxt, new))
        return paths

    # ------------------------------------------------------------------ execution
    def execute_relationship(self, executor: QueryExecutor, rel_key: str | int, *, source_ids: list[str] | None = None,
                             target_ids: list[str] | None = None, limit: int = 500, purpose: str | None = None,
                             population: dict[str, Any] | None = None) -> dict[str, Any]:
        rel = self.relationship(rel_key)
        if rel is None:
            raise RelationshipError(f"Relationship '{rel_key}' is not defined in the ontology")
        if not rel.active:
            raise RelationshipError(f"Relationship '{rel.key}' is inactive")
        impl = self.active_implementation(rel)
        if impl is None:
            raise RelationshipError(f"Relationship '{rel.key}' has no active implementation")
        base = impl.query_template.strip().rstrip(";")
        where, params = [], {}
        if source_ids is not None:
            where.append(f"r.{impl.source_key} = ANY(:source_ids)")
            params["source_ids"] = [str(x) for x in source_ids]
        if target_ids is not None:
            where.append(f"r.{impl.target_key} = ANY(:target_ids)")
            params["target_ids"] = [str(x) for x in target_ids]
        sql = f"SELECT r.* FROM (\n{base}\n) AS r" + (" WHERE " + " AND ".join(where) if where else "")
        # validate the implementation itself (wrapping hides inner column checks from alias logic)
        v = executor.validate(base)
        if not v.ok:
            raise RelationshipError(f"Implementation of '{rel.key}' failed validation: {'; '.join(v.errors)}")
        if population:  # an analysis of a working set resolves the relationship within that set (analytics.population)
            from secforce_shared.data_access.population import restrict

            sql, extra, _ = restrict(sql, population)
            params.update(extra)
        res = executor.run(sql, params, purpose=purpose or f"Resolve relationship {rel.name}", provider=impl.provider, max_rows=limit)
        return {"relationship": {"key": rel.key, "name": rel.name, "source": rel.source_entity, "target": rel.target_entity,
                                 "cardinality": rel.cardinality, "domain": rel.domain},
                "implementation": {"version": impl.version, "source_key": impl.source_key, "target_key": impl.target_key,
                                   "provider": impl.provider},
                "columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated,
                "duration_ms": res.duration_ms, "sql": sql}

    # ------------------------------------------------------------------ LLM context
    def schema_context(self, entity_keys: list[str] | None = None, max_entities: int = 12) -> str:
        ents = [e for e in self.entities() if not entity_keys or e.key in entity_keys][:max_entities]
        lines = []
        for e in ents:
            cols = ", ".join(f"{a.column_name} ({a.data_type})" for a in e.attributes)
            lines.append(f"- {e.name} [{e.key}] table {e.source_table} pk {e.primary_key}: {cols}")
        keys = {e.key for e in ents}
        for r in self.relationships(active_only=True):
            if r.source_entity in keys or r.target_entity in keys:
                impl = self.active_implementation(r)
                jk = "; ".join(f"{j.get('source')} = {j.get('target')}" for j in (impl.join_keys if impl else []) or [])
                lines.append(f"- REL {r.source_entity} {r.name} {r.target_entity} ({r.cardinality}) join: {jk}")
        return "\n".join(lines)
