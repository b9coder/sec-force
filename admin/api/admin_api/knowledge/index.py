"""Knowledge registry retrieval across the seven components (read-only, built on the existing tables).

`KnowledgeIndex` is a request-scoped view over the real sources of truth: the Studio registry (every version), the
capability catalog, playbooks and the ontology. It is rebuilt per request, so it never drifts from them, and it is never
written to. It supports search by name, description, domain, entity and meaning (TF-IDF over names, synonyms,
definitions and keywords, with glossary/ontology synonym expansion), record lookup, and a dependency graph (what a
record uses, what uses it).
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from admin_api.knowledge.components import KIND_LABELS, component_of
from secforce_shared.catalog import capability_to_dict, playbook_to_dict
from secforce_shared.models import Capability, OntologyEntity, OntologyRelationship, Playbook, StudioArtifact
from secforce_shared.studio import registry

_WORD = re.compile(r"[a-z0-9]+")
_TABLE = re.compile(r"\b(secdata\.[a-z_][a-z0-9_]*)\b", re.I)
STOP = {"the", "a", "an", "of", "to", "for", "and", "or", "in", "on", "with", "by", "is", "are", "be", "that", "this", "what", "which",
        "how", "my", "our", "we", "i", "me", "it", "as", "at", "from", "help", "create", "new", "add", "define", "make", "please", "can",
        "you", "should", "would", "existing", "all", "any", "into", "their", "its", "there", "do", "does", "need", "want", "about"}


def stem(w: str) -> str:
    for suf, rep in (("ies", "y"), ("ness", ""), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) > len(suf) + 3:
            return w[: -len(suf)] + rep
    return w


def tokens(text: str) -> list[str]:
    return [stem(w) for w in _WORD.findall((text or "").lower()) if w not in STOP]


def norm_name(text: str) -> str:
    return " ".join(tokens(text))


@dataclass
class Record:
    kind: str
    key: str
    name: str
    domain: str | None
    description: str = ""
    status: str = "published"
    version: int | None = None
    published_version: int | None = None
    synonyms: list[str] = field(default_factory=list)
    spec: dict[str, Any] = field(default_factory=dict)
    refs: dict[str, list[str]] = field(default_factory=dict)  # kind -> keys this record uses
    provides: list[str] = field(default_factory=list)  # classification labels etc. this record establishes
    owner: str = ""
    updated_at: str | None = None
    effective_to: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def ref(self) -> str:
        return f"{self.kind}:{self.key}"

    @property
    def component(self) -> str:
        return component_of(self.kind)

    def text(self) -> str:
        sp = self.spec or {}
        parts = [self.name, self.name, self.name, self.key.replace("_", " ").replace(".", " "), " ".join(self.synonyms) * 2, self.description,
                 str(sp.get("definition") or ""), str(sp.get("business_objective") or ""), " ".join(map(str, sp.get("keywords") or [])),
                 " ".join(map(str, sp.get("example_questions") or [])), str(sp.get("methodology") or "")[:400],
                 " ".join((sp.get("classification") or {}).values()) if isinstance(sp.get("classification"), dict) else "",
                 " ".join(self.provides)]
        return " ".join(p for p in parts if p)

    def summary(self, with_spec: bool = False) -> dict[str, Any]:
        d = {"ref": self.ref, "kind": self.kind, "kind_label": KIND_LABELS.get(self.kind, self.kind), "component": self.component,
             "key": self.key, "name": self.name, "domain": self.domain, "description": self.description, "status": self.status,
             "version": self.version, "published_version": self.published_version, "synonyms": self.synonyms, "refs": self.refs,
             "provides": self.provides, "owner": self.owner, "updated_at": self.updated_at, "effective_to": self.effective_to, **self.extra}
        if with_spec:
            d["spec"] = self.spec
        return d

    @property
    def is_live(self) -> bool:
        return self.status == "published"

    @property
    def is_expired(self) -> bool:
        try:
            return bool(self.effective_to) and date.fromisoformat(str(self.effective_to)[:10]) < date.today()
        except ValueError:
            return False


def tables_in(text: str) -> list[str]:
    return sorted({t.lower() for t in _TABLE.findall(text or "")})


# ----------------------------------------------------------------------------- reference extraction per kind
def refs_for(kind: str, spec: dict[str, Any]) -> tuple[dict[str, list[str]], list[str]]:
    sp = spec or {}
    refs: dict[str, set[str]] = defaultdict(set)
    provides: list[str] = []
    if kind == "security_context":
        at = sp.get("applies_to") or {}
        for e in [at.get("entity"), *(at.get("related") or [])]:
            if e:
                refs["ontology_entity"].add(e)
        for r in _leaf_rules(sp.get("conditions")):
            ent = r.get("entity") or at.get("entity")
            if r.get("entity"):
                refs["ontology_entity"].add(r["entity"])
            if r.get("attribute") and ent:
                refs["ontology_attribute"].add(f"{ent}.{r['attribute']}")
            if r.get("classification"):
                refs["classification"].add(r["classification"])
            if r.get("metric") and r["metric"] not in ("count",):
                refs["metric"].add(r["metric"])
        for k in sp.get("references") or []:
            refs["security_context"].add(k)
        lab = (sp.get("classification") or {}).get("label")
        if lab:
            provides.append(lab)
    elif kind == "glossary_term":
        refs["metric"].update(sp.get("related_metrics") or [])
        refs["ontology_entity"].update(sp.get("related_entities") or [])
    elif kind == "metric":
        refs["ontology_entity"].update(sp.get("required_entities") or [])
        refs["table"].update(tables_in(f"{sp.get('from', '')} {' '.join(str((d or {}).get('join', '')) for d in (sp.get('dimensions') or {}).values())}"))
    elif kind == "query_template":
        refs["ontology_entity"].update(sp.get("entities") or [])
        refs["table"].update(tables_in(sp.get("sql", "")))
        if sp.get("output_schema"):
            refs["output_schema"].add(sp["output_schema"])
    elif kind == "data_source":
        refs["table"].update(t.lower() for t in sp.get("tables") or [])
    elif kind in ("capability", "capability_revision"):
        refs["ontology_entity"].update(sp.get("required_entities") or [])
        refs["ontology_relationship"].update(sp.get("required_relationships") or [])
        refs["ontology_attribute"].update(a for a in sp.get("required_attributes") or [] if isinstance(a, str))
        refs["metric"].update(sp.get("required_metrics") or [])
        if sp.get("playbook_key"):
            refs["playbook"].add(sp["playbook_key"])
        if sp.get("output_schema"):
            refs["output_schema"].add(sp["output_schema"])
        refs["capability"].update(sp.get("follow_ups") or [])
        refs["table"].update(tables_in(str((sp.get("parameters") or {}).get("query", ""))))
    elif kind in ("playbook", "playbook_revision"):
        for s in sp.get("steps") or []:
            if s.get("query_key"):
                refs["query_template"].add(s["query_key"])
            if s.get("metric_key"):
                refs["metric"].add(s["metric_key"])
            if s.get("relationship"):
                refs["ontology_relationship"].add(s["relationship"])
            if s.get("capability_id") or s.get("capability"):
                refs["capability"].add(s.get("capability_id") or s.get("capability"))
            refs["table"].update(tables_in(str(s.get("sql", ""))))
    elif kind == "policy":
        if sp.get("scope") == "capability" and sp.get("target"):
            refs["capability"].add(sp["target"])
    elif kind == "ontology_relationship":
        refs["ontology_entity"].update(x for x in (sp.get("source_entity"), sp.get("target_entity")) if x)
    elif kind == "ontology_attribute":
        if sp.get("entity"):
            refs["ontology_entity"].add(sp["entity"])
    return {k: sorted(v) for k, v in refs.items() if v}, provides


def _leaf_rules(cond: Any) -> Iterable[dict[str, Any]]:
    if not isinstance(cond, dict):
        return
    if "rules" in cond:
        for r in cond.get("rules") or []:
            yield from _leaf_rules(r)
    else:
        yield cond


# ----------------------------------------------------------------------------- index
class KnowledgeIndex:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.records: list[Record] = []
        self.versions: dict[str, list[Record]] = {}  # "kind:key" -> every registry version (newest first)
        self._load()
        self._df: Counter = Counter()
        self._vecs: list[dict[str, float]] = []
        self._build_tfidf()
        self._synonyms = self._synonym_map()

    # ------------------------------------------------------------------ loading
    def _load(self) -> None:
        db = self.db
        rows = list(db.scalars(select(StudioArtifact).order_by(StudioArtifact.kind, StudioArtifact.key, StudioArtifact.version.desc())))
        by_key: dict[tuple[str, str], list[StudioArtifact]] = defaultdict(list)
        for a in rows:
            by_key[(a.kind, a.key)].append(a)
        for (kind, key), vs in by_key.items():
            if kind == "eval_case":
                continue
            pub = next((v for v in vs if v.status == registry.LIVE), None)
            recs = [self._from_artifact(v, pub.version if pub else None) for v in vs]
            self.versions[f"{kind}:{key}"] = recs
            if kind in ("capability_revision", "playbook_revision"):
                continue  # pending revisions are attached to the live capability / playbook below
            self.records.append(next((r for r in recs if r.status == registry.LIVE), recs[0]))
        revisions = {(k.split(":", 1)[0], k.split(":", 1)[1]): v for k, v in self.versions.items()
                     if k.startswith(("capability_revision:", "playbook_revision:"))}
        for c in db.scalars(select(Capability)):
            d = capability_to_dict(c)
            spec = {k: v for k, v in d.items() if k not in ("id", "version", "last_test_status", "last_test_at", "last_test_summary", "updated_at")}
            refs, _ = refs_for("capability", spec)
            status = "published" if (c.approval_status or "published") == "published" and c.status == "active" else (
                "inactive" if c.status == "inactive" else (c.approval_status or "draft"))
            pend = [r for r in revisions.get(("capability_revision", c.id), []) if r.status in ("draft", "in_review", "approved", "rejected")]
            self.records.append(Record("capability", c.id, c.name, c.domain, c.description, status, c.version, c.version if status == "published" else None,
                                       list(c.keywords or [])[:12], spec, refs, [], c.owner or "", d.get("updated_at"),
                                       extra={"pending_revision": pend[0].version if pend else None, "category": c.category}))
        cap_ids = {c.key for c in self.records if c.kind == "capability"}
        for (kind, key), vs in revisions.items():  # brand-new capabilities / playbooks that exist only as revisions
            if kind == "capability_revision" and key not in cap_ids:
                self.records.append(vs[0])
        for p in db.scalars(select(Playbook)):
            d = playbook_to_dict(p)
            spec = {k: v for k, v in d.items() if k not in ("key", "version", "updated_at")}
            refs, _ = refs_for("playbook", spec)
            pend = [r for r in revisions.get(("playbook_revision", p.key), []) if r.status in ("draft", "in_review", "approved", "rejected")]
            self.records.append(Record("playbook", p.key, p.name, p.domain, p.description, p.status or "published", p.version,
                                       p.version if (p.status or "published") == "published" else None, [], spec, refs, [], p.owner or "",
                                       d.get("updated_at"), extra={"pending_revision": pend[0].version if pend else None, "is_template": p.is_template}))
        pb_keys = {r.key for r in self.records if r.kind == "playbook"}
        for (kind, key), vs in revisions.items():
            if kind == "playbook_revision" and key not in pb_keys:
                self.records.append(vs[0])
        for e in db.scalars(select(OntologyEntity).options(selectinload(OntologyEntity.attributes))):
            attrs = [{"name": a.name, "column": a.column_name, "type": a.data_type, "description": a.description, "synonyms": a.synonyms or [],
                      "important": a.is_important} for a in e.attributes]
            spec = {"business_definition": e.business_definition, "source_table": e.source_table, "primary_key": e.primary_key,
                    "attributes": attrs, "sensitivity": e.sensitivity, "secondary_domains": e.secondary_domains or []}
            self.records.append(Record("ontology_entity", e.key, e.name, e.domain, e.description, "published", None, None, list(e.synonyms or []),
                                       spec, {"table": [e.source_table.lower()]}, [], e.owner or "",
                                       e.updated_at.isoformat() if e.updated_at else None))
            for a in attrs:
                self.records.append(Record("ontology_attribute", f"{e.key}.{a['name']}", f"{e.name} {a['name'].replace('_', ' ')}", e.domain,
                                           a["description"], "published", None, None, a["synonyms"],
                                           {"entity": e.key, "column": a["column"], "data_type": a["type"], "important": a["important"]},
                                           {"ontology_entity": [e.key]}))
        for r in db.scalars(select(OntologyRelationship).options(selectinload(OntologyRelationship.implementations))):
            impl = next((i for i in r.implementations if i.active), None)
            spec = {"name": r.name, "source_entity": r.source_entity, "target_entity": r.target_entity, "cardinality": r.cardinality,
                    "business_meaning": r.business_meaning, "directionality": r.directionality, "active": r.active,
                    "implementation": {"query_template": impl.query_template, "source_key": impl.source_key, "target_key": impl.target_key} if impl else None}
            refs, _ = refs_for("ontology_relationship", spec)
            if impl:
                refs["table"] = tables_in(impl.query_template)
            self.records.append(Record("ontology_relationship", r.key, f"{r.source_entity} {r.name} {r.target_entity}", r.domain, r.description,
                                       "published" if r.active else "inactive", None, None, [], spec, refs,
                                       updated_at=r.updated_at.isoformat() if r.updated_at else None))

    @staticmethod
    def _from_artifact(a: StudioArtifact, published_version: int | None) -> Record:
        refs, provides = refs_for(a.kind, a.spec or {})
        syn = list((a.spec or {}).get("synonyms") or [])
        if a.kind == "security_context":
            term = ((a.spec or {}).get("classification") or {}).get("term")
            syn += [term] if term and term != a.name else []
        eff_to = getattr(a, "effective_to", None)
        return Record(a.kind, a.key, a.name, a.domain, a.description or "", a.status, a.version, published_version, syn, a.spec or {}, refs,
                      provides, a.owner or "", a.updated_at.isoformat() if a.updated_at else None,
                      eff_to.isoformat() if eff_to else None,
                      extra={"created_by": a.created_by, "change_note": a.change_note, "approved_by": a.approved_by, "validation_ok": (a.validation or {}).get("ok")})

    # ------------------------------------------------------------------ tf-idf
    def _build_tfidf(self) -> None:
        docs = [Counter(tokens(r.text())) for r in self.records]
        for d in docs:
            self._df.update(set(d))
        n = max(len(docs), 1)
        for d in docs:
            vec = {t: (1 + math.log(c)) * math.log(1 + n / (1 + self._df[t])) for t, c in d.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            self._vecs.append({t: v / norm for t, v in vec.items()})

    def _vector(self, text: str) -> dict[str, float]:
        n = max(len(self.records), 1)
        c = Counter(tokens(text))
        vec = {t: (1 + math.log(k)) * math.log(1 + n / (1 + self._df.get(t, 0))) for t, k in c.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {t: v / norm for t, v in vec.items()}

    def similarity(self, a: str, b: str) -> float:
        va, vb = self._vector(a), self._vector(b)
        return round(sum(v * vb.get(t, 0.0) for t, v in va.items()), 4)

    def _synonym_map(self) -> dict[str, str]:
        """Phrase -> canonical name, from glossary terms, ontology entities/attributes and security context terms."""
        out: dict[str, str] = {}
        for r in self.records:
            if r.kind in ("glossary_term", "ontology_entity", "security_context", "ontology_attribute") and r.is_live or r.kind == "ontology_entity":
                for s in r.synonyms:
                    if s and len(s) > 2:
                        out[s.lower()] = r.name
        return out

    def expand(self, text: str) -> str:
        low = f" {text.lower()} "
        extra = [canon for syn, canon in self._synonyms.items() if f" {syn} " in low]
        return text + (" " + " ".join(extra) if extra else "")

    # ------------------------------------------------------------------ queries
    def search(self, query: str, *, kinds: list[str] | None = None, components: list[str] | None = None, domain: str | None = None,
               entity: str | None = None, status: str | None = None, limit: int = 10, min_score: float = 0.05,
               include_attributes: bool = False) -> list[dict[str, Any]]:
        qv = self._vector(self.expand(query))
        qnorm = norm_name(query)
        out = []
        for r, vec in zip(self.records, self._vecs):
            if kinds and r.kind not in kinds:
                continue
            if components and r.component not in components:
                continue
            if r.kind == "ontology_attribute" and not include_attributes and not (kinds and "ontology_attribute" in kinds):
                continue
            if domain and r.domain not in (domain, None, "shared", "cross_domain"):
                continue
            if status and r.status != status:
                continue
            if entity and entity not in (r.refs.get("ontology_entity") or []) and r.key != entity:
                continue
            score = sum(v * vec.get(t, 0.0) for t, v in qv.items())
            if qnorm and (norm_name(r.name) == qnorm or any(norm_name(s) == qnorm for s in r.synonyms)):
                score += 0.6
            elif qnorm and norm_name(r.name) and (norm_name(r.name) in qnorm or qnorm in norm_name(r.name)):
                score += 0.2
            if score >= min_score:
                out.append((score, r))
        out.sort(key=lambda x: (-x[0], x[1].kind, x[1].key))
        return [{**r.summary(), "score": round(s, 3)} for s, r in out[:limit]]

    def get(self, kind: str, key: str) -> Record | None:
        live = {"capability_revision": "capability", "playbook_revision": "playbook"}.get(kind, kind)
        rec = next((r for r in self.records if r.kind == live and r.key == key), None)
        if rec is None and live != kind:
            rec = next((r for r in self.records if r.kind == kind and r.key == key), None)
        return rec

    def find(self, kind: str, key: str) -> Record | None:
        """Any record of this kind and key, including revisions of live capabilities/playbooks."""
        return self.get(kind, key) or next((r for r in self.records if r.key == key and r.kind.startswith(kind)), None)

    def by_kind(self, kind: str) -> list[Record]:
        return [r for r in self.records if r.kind == kind]

    def entity(self, key: str) -> Record | None:
        return self.get("ontology_entity", key)

    def entity_for_table(self, table: str) -> Record | None:
        return next((r for r in self.by_kind("ontology_entity") if (r.spec.get("source_table") or "").lower() == table.lower()), None)

    def attribute(self, entity: str, name: str) -> Record | None:
        return self.get("ontology_attribute", f"{entity}.{name}")

    def classification_owner(self, label: str) -> list[Record]:
        return [r for r in self.records if label in r.provides]

    def version_history(self, kind: str, key: str) -> list[dict[str, Any]]:
        dk = {"capability": "capability_revision", "playbook": "playbook_revision"}.get(kind, kind)
        return [v.summary() for v in self.versions.get(f"{dk}:{key}", [])]

    def dependencies(self, kind: str, key: str) -> dict[str, Any]:
        """What the record uses (resolved, with status) and what uses it."""
        rec = self.find(kind, key)
        if rec is None:
            return {"record": None, "uses": [], "used_by": []}
        uses = []
        for rk, keys in rec.refs.items():
            for k in keys:
                target = self._resolve(rk, k)
                uses.append({"kind": rk, "key": k, "exists": target is not None or rk == "table",
                             "status": target.status if target else None, "name": target.name if target else None})
        used_by = []
        for r in self.records:
            if r is rec:
                continue
            if key in (r.refs.get(rec.kind) or []) or (rec.kind in ("capability", "capability_revision") and key in (r.refs.get("capability") or [])) \
                    or (rec.kind in ("playbook", "playbook_revision") and key in (r.refs.get("playbook") or [])) \
                    or any(lbl in (r.refs.get("classification") or []) for lbl in rec.provides):
                used_by.append({"kind": r.kind, "key": r.key, "name": r.name, "status": r.status})
            elif rec.kind == "ontology_entity" and rec.key in (r.refs.get("ontology_entity") or []) and r.kind != "ontology_attribute":
                used_by.append({"kind": r.kind, "key": r.key, "name": r.name, "status": r.status})
        return {"record": rec.summary(), "uses": uses, "used_by": used_by}

    def _resolve(self, kind: str, key: str) -> Record | None:
        if kind == "classification":
            owners = self.classification_owner(key)
            return next((o for o in owners if o.is_live), owners[0] if owners else None)
        if kind == "ontology_attribute" and "." in key:
            return self.get("ontology_attribute", key)
        return self.get(kind, key)

    def stats(self) -> dict[str, Any]:
        c: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for r in self.records:
            c[r.component][r.status] += 1
        return {k: dict(v) for k, v in c.items()}
