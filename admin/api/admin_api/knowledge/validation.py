"""Cross-component validation for proposed knowledge changes (deterministic first; LLM only as an advisory layer).

Five dimensions, each producing structured findings:

* duplicate          the same or a semantically equivalent definition, metric, capability, playbook or ontology concept
* semantic_conflict  contradictory definitions, classification criteria, formulas, thresholds or relationship readings
* dependency         references to ontology concepts, metrics, capabilities, playbooks, queries and output contracts
* schema             required fields, types, structured conditions, compiled SQL (the Studio's own per-kind validators)
* lifecycle          referenced records' approval state, expiry, open drafts, overwrite protection and permissions

A finding is {dimension, severity: error|warning|info, code, message, related: [...], guidance, options: [...], source}.
`error` blocks submission; `warning` needs a human look; `info` explains something resolved (e.g. a dependency that the
same change set publishes first). Only deterministic checks may produce errors: LLM findings are capped at warning.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from admin_api.knowledge.components import KIND_LABELS, STAGED_KINDS, available_kinds, draft_kind, live_kind
from admin_api.knowledge.index import KnowledgeIndex, Record, norm_name, refs_for, tables_in, tokens

DIMENSIONS = {
    "duplicate": "Duplicate detection",
    "semantic_conflict": "Semantic conflicts",
    "dependency": "Dependency validation",
    "schema": "Schema and technical validation",
    "lifecycle": "Lifecycle and governance",
}
_NUM = re.compile(r"(\d+(?:\.\d+)?)\s*(%|percent|days?|hours?|d\b)", re.I)
SLUG = re.compile(r"^[a-z][a-z0-9_.\-]{1,140}$")


@dataclass
class Proposal:
    kind: str  # record kind as the index sees it (capability / playbook for catalog records)
    key: str
    action: str = "create"  # create | update | retire | reuse | verify
    name: str = ""
    domain: str | None = None
    description: str = ""
    spec: dict[str, Any] = field(default_factory=dict)
    base_version: int | None = None
    artifact_version: int | None = None  # the registry version this change set already drafted (if any)

    @property
    def registry_kind(self) -> str:
        return draft_kind(self.kind)

    @property
    def refs(self) -> dict[str, list[str]]:
        return refs_for(self.kind, self.spec)[0]

    @property
    def provides(self) -> list[str]:
        return refs_for(self.kind, self.spec)[1]

    def text(self) -> str:
        sp = self.spec or {}
        return " ".join(str(x) for x in (self.name, self.description, sp.get("definition", ""), sp.get("business_objective", ""),
                                          " ".join(sp.get("synonyms") or []), (sp.get("classification") or {}).get("term", "")) if x)


def finding(dimension: str, severity: str, code: str, message: str, *, related: list[dict[str, Any]] | None = None, guidance: str = "",
            options: list[dict[str, str]] | None = None, source: str = "deterministic", item: str | None = None) -> dict[str, Any]:
    return {"dimension": dimension, "severity": severity, "code": code, "message": message, "related": related or [], "guidance": guidance,
            "options": options or [], "source": source, "item": item}


def rel(r: Record) -> dict[str, Any]:
    return {"kind": r.kind, "key": r.key, "name": r.name, "status": r.status, "version": r.published_version or r.version,
            "kind_label": KIND_LABELS.get(r.kind, r.kind)}


class Validator:
    """Validates proposals against the live registry and against each other (one change set)."""

    def __init__(self, db: Session, index: KnowledgeIndex, siblings: list[Proposal] | None = None, actor: Any = None,
                 llm: Any = None) -> None:
        self.db, self.idx, self.actor, self.llm = db, index, actor, llm
        self.siblings = siblings or []

    # ------------------------------------------------------------------ sibling resolution
    def _sibling(self, kind: str, key: str) -> Proposal | None:
        for p in self.siblings:
            if p.action in ("create", "update") and p.key == key and live_kind(p.kind) == live_kind(kind):
                return p
            if kind == "ontology_attribute" and p.kind == "ontology_attribute" and f"{p.spec.get('entity')}.{p.spec.get('name')}" == key:
                return p
            if kind == "classification" and key in p.provides:
                return p
        return None

    def _sibling_keys(self) -> set[str]:
        out = set()
        for p in self.siblings:
            out.add(p.key)
            out.update(p.provides)
            if p.kind == "ontology_attribute":
                out.add(f"{p.spec.get('entity')}.{p.spec.get('name')}")
                out.add(str(p.spec.get("name")))
        return out

    # ------------------------------------------------------------------ entry point
    def validate(self, p: Proposal, *, semantic: bool = True) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if p.action in ("reuse", "verify"):
            return self._verify_existing(p)
        if p.action == "retire":
            return self._retire(p)
        out += self._schema(p)
        out += self._dependencies(p)
        out += self._lifecycle(p)
        out += self._duplicates(p)
        out += self._conflicts(p)
        if semantic and self.llm is not None and getattr(self.llm, "is_live", False):
            out += self._llm_semantic(p)
        for f in out:
            f["item"] = f.get("item") or p.key
        return _dedupe(out)

    # ------------------------------------------------------------------ schema / technical
    def _schema(self, p: Proposal) -> list[dict[str, Any]]:
        out = []
        if p.kind not in available_kinds() and p.registry_kind not in available_kinds():
            return [finding("schema", "error", "kind_unavailable", f"{KIND_LABELS.get(p.kind, p.kind)} is not available in this installation")]
        if p.kind not in ("capability", "capability_revision") and p.kind not in STAGED_KINDS and not SLUG.match(p.key or ""):
            out.append(finding("schema", "error", "invalid_key", f"key '{p.key}' must be lower case letters, digits, '.', '_' or '-'",
                               guidance="Use a dotted, domain-prefixed key such as 'vm.remediation_effectiveness'."))
        if not (p.name or "").strip():
            out.append(finding("schema", "error", "missing_name", "a name is required"))
        if p.kind in STAGED_KINDS:
            return out + self._schema_ontology(p)
        from admin_api.studio import kinds as studio_kinds
        from secforce_shared.models import StudioArtifact

        art = StudioArtifact(kind=p.registry_kind, key=p.key, version=p.artifact_version or 1, name=p.name, domain=p.domain,
                             description=p.description, spec=p.spec or {}, status="draft")
        try:
            errors, warnings, _ = studio_kinds.validate(self.db, art)
        except Exception as e:  # e.g. the agent service is unreachable for playbook step types
            errors, warnings = [], [f"could not run every technical check ({type(e).__name__}: {str(e)[:160]})"]
        finally:
            if art in self.db:
                self.db.expunge(art)
        sib = self._sibling_keys()
        for e in errors:
            hit = next((k for k in sib if k and f"'{k}'" in e), None)
            if hit and any(w in e for w in ("not published", "not in the ontology", "not found", "has no published", "publish it first",
                                            "is draft", "is in_review", "does not exist", "is not established")):
                out.append(finding("dependency", "info", "resolved_in_change_set", f"{e}: this change set publishes '{hit}' first",
                                   guidance="Publishing follows dependency order, so the reference resolves at publish time."))
            elif "already established by" in e or "ambiguous terminology" in e:
                out.append(finding("semantic_conflict", "error", "label_in_use", e,
                                   guidance="Extend the existing definition, or give this one a distinct, scoped classification."))
            else:
                out.append(finding("schema", "error", "studio_validation", e))
        for w in warnings:
            hit = next((k for k in sib if k and f"'{k}'" in w), None)
            out.append(finding("schema", "info" if hit else "warning", "studio_warning", w + (f" (this change set adds '{hit}')" if hit else "")))
        return out

    def _schema_ontology(self, p: Proposal) -> list[dict[str, Any]]:
        from secforce_shared.data_access.executor import QueryExecutor, physical_columns

        sp, out = p.spec or {}, []
        cols = {t: {c["name"].lower() for c in cs} for t, cs in physical_columns().items()}
        if p.kind == "ontology_entity":
            t = (sp.get("source_table") or "").lower()
            if not t:
                out.append(finding("schema", "error", "missing_table", "an entity needs a source table"))
            elif t not in cols:
                out.append(finding("schema", "error", "unknown_table", f"table '{t}' does not exist in the analytical data"))
            elif sp.get("primary_key") and sp["primary_key"].lower() not in cols[t]:
                out.append(finding("schema", "error", "unknown_column", f"primary key '{sp['primary_key']}' is not a column of {t}"))
            if not p.domain:
                out.append(finding("schema", "error", "missing_domain", "an entity needs a domain"))
        elif p.kind == "ontology_attribute":
            ent = self.idx.entity(sp.get("entity") or "") or (self._sibling("ontology_entity", sp.get("entity") or "") and None)
            if not sp.get("entity"):
                out.append(finding("schema", "error", "missing_entity", "an attribute needs its entity"))
            table = (ent.spec.get("source_table") if ent else (self._sibling("ontology_entity", sp.get("entity", "")) or Proposal("", "")).spec.get("source_table")) or ""
            col = (sp.get("column") or sp.get("name") or "").lower()
            if table and col and col not in cols.get(table.lower(), set()):
                out.append(finding("dependency", "error", "column_missing", f"column '{col}' does not exist in {table}: the data model cannot support "
                                   f"attribute '{sp.get('name')}' yet", guidance="Ask the data platform team to add the column, or map the attribute "
                                   "to an existing column.", options=[{"action": "revise", "label": "Map to an existing column"}]))
            if sp.get("data_type") and sp["data_type"] not in ("string", "number", "integer", "boolean", "date", "timestamp", "float"):
                out.append(finding("schema", "error", "bad_type", f"unsupported data type '{sp['data_type']}'"))
        elif p.kind == "ontology_relationship":
            for side in ("source_entity", "target_entity"):
                k = sp.get(side)
                if not k:
                    out.append(finding("schema", "error", f"missing_{side}", f"'{side}' is required"))
            if sp.get("cardinality") and sp["cardinality"] not in ("one-to-one", "one-to-many", "many-to-one", "many-to-many"):
                out.append(finding("schema", "error", "bad_cardinality", f"cardinality '{sp['cardinality']}' is not valid"))
            impl = (sp.get("implementation") or {}).get("query_template")
            if impl:
                v = QueryExecutor(self.db).validate(impl)
                if not v.ok:
                    out.append(finding("schema", "error", "unsafe_sql", "relationship SQL: " + "; ".join(v.errors)))
            else:
                out.append(finding("dependency", "warning", "no_implementation", "no retrieval implementation: agents cannot traverse it",
                                   guidance="Add a read-only SQL implementation returning the source and target keys."))
        return out

    # ------------------------------------------------------------------ dependencies
    def _dependencies(self, p: Proposal) -> list[dict[str, Any]]:
        out = []
        sp = p.spec or {}
        hard = p.kind in ("metric", "capability", "capability_revision", "playbook", "playbook_revision", "query_template")
        for rk, keys in p.refs.items():
            for k in keys:
                if rk == "table":
                    continue
                target = self.idx._resolve(rk, k)
                sib = self._sibling(rk, k)
                if target is None and sib is None:
                    sev = "error" if hard or rk == "ontology_entity" else "warning"
                    if rk == "ontology_attribute":
                        ent, _, attr = k.partition(".")
                        if self.idx.entity(ent) is None and self._sibling("ontology_entity", ent) is None:
                            continue  # reported as a missing entity
                        out.append(finding("dependency", sev, "missing_attribute", f"'{k}' is not an attribute in the ontology",
                                           guidance=f"Add '{attr}' to the {ent} entity (if the data has it), or base the rule on an existing attribute.",
                                           options=[{"action": "add_attribute", "label": f"Add '{attr}' to the ontology"},
                                                    {"action": "revise", "label": "Use an existing attribute"}]))
                    elif rk == "classification":
                        out.append(finding("dependency", "warning", "unknown_classification",
                                           f"classification '{k}' is not established by any security context definition",
                                           guidance="Define it first, or reference an existing classification."))
                    elif rk == "capability" and p.kind in ("capability", "capability_revision"):
                        out.append(finding("dependency", "warning", "missing_follow_up", f"follow-up capability '{k}' does not exist"))
                    else:
                        out.append(finding("dependency", sev, f"missing_{rk}", f"{KIND_LABELS.get(rk, rk)} '{k}' does not exist",
                                           guidance=f"Create the {KIND_LABELS.get(rk, rk).lower()} in this change set, or reference an existing one."))
                elif sib is not None and target is None:
                    out.append(finding("dependency", "info", "resolved_in_change_set", f"{KIND_LABELS.get(rk, rk)} '{k}' is added by this change set",
                                       guidance="It is published first."))
        if p.kind == "metric":
            out += self._metric_columns(sp)
        if p.kind in ("capability", "capability_revision"):
            out += self._output_contract(sp)
        if p.kind == "security_context":
            ent = (sp.get("applies_to") or {}).get("entity")
            if ent and self.idx.entity(ent) is None and self._sibling("ontology_entity", ent) is None:
                pass  # reported above as missing entity
        return out

    def _metric_columns(self, sp: dict[str, Any]) -> list[dict[str, Any]]:
        """Columns the formula reads must exist; columns of entity tables should be modelled as ontology attributes."""
        import sqlglot
        from sqlglot import exp

        from secforce_shared.data_access.executor import physical_columns

        out = []
        if not sp.get("from") or not sp.get("value"):
            return out
        sql = f"SELECT {sp['value']} FROM {sp['from']}" + (f" WHERE {sp['where']}" if sp.get("where") else "")
        try:
            tree = sqlglot.parse_one(sql.replace(":since", "NOW()").replace(":until", "NOW()"), read="postgres")
        except Exception:
            return out  # the Studio validator reports the syntax error
        aliases = {}
        for t in tree.find_all(exp.Table):
            full = f"{t.db}.{t.name}".lower() if t.db else t.name.lower()
            aliases[(t.alias_or_name or t.name).lower()] = full
        phys = {t: {c["name"].lower() for c in cs} for t, cs in physical_columns().items()}
        unmodelled = set()
        for c in tree.find_all(exp.Column):
            table = aliases.get((c.table or "").lower())
            if not table:
                continue
            col = c.name.lower()
            if col not in phys.get(table, set()):
                out.append(finding("dependency", "error", "unknown_column", f"the formula reads {table}.{col}, which does not exist"))
                continue
            ent = self.idx.entity_for_table(table)
            if ent and not any(a.get("column", "").lower() == col for a in ent.spec.get("attributes") or []) and col != (ent.spec.get("primary_key") or "").lower() \
                    and not col.endswith("_id"):
                unmodelled.add(f"{ent.key}.{col}")
        for k in sorted(unmodelled):
            out.append(finding("dependency", "warning", "attribute_not_in_ontology", f"the formula uses '{k}', which exists in the data but is not "
                               "an ontology attribute", guidance="Add it to the ontology so analysts and agents can reason about it by name.",
                               options=[{"action": "add_attribute", "label": "Add it to the ontology"}]))
        return out

    def _output_contract(self, sp: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        key = sp.get("output_schema")
        if not key:
            out.append(finding("dependency", "warning", "no_output_contract", "no output contract: answers from this capability are not checked for conformance",
                               guidance="Reference an output schema such as 'security_signal'."))
            return out
        schema = self.idx.get("output_schema", key)
        sib = self._sibling("output_schema", key)
        fields_ = {f.get("name") for f in ((schema.spec if schema else (sib.spec if sib else {})) or {}).get("fields") or []}
        expected = sp.get("expected_output") or {}
        want = expected.get("fields") if isinstance(expected, dict) else None
        if fields_ and isinstance(want, list):
            missing = [f for f in want if f not in fields_]
            if missing:
                out.append(finding("dependency", "error", "output_contract_mismatch",
                                   f"expected outputs {missing} are not fields of output contract '{key}'",
                                   guidance="Align the capability's expected output with the contract, or choose a contract that carries these fields."))
        return out

    # ------------------------------------------------------------------ lifecycle / governance
    def _lifecycle(self, p: Proposal) -> list[dict[str, Any]]:
        out = []
        existing = self.idx.find(p.kind, p.key) if p.kind not in STAGED_KINDS else self.idx.get(p.kind, self._staged_key(p))
        own_draft = (existing is not None and p.artifact_version is not None and existing.version == p.artifact_version
                     and not existing.published_version)  # the change set's own draft of this new record
        if p.action == "create" and existing is not None and not own_draft:
            out.append(finding("lifecycle", "error", "already_exists", f"{KIND_LABELS.get(p.kind, p.kind)} '{p.key}' already exists",
                               related=[rel(existing)], guidance="Update the existing record (a new draft version) instead of creating another one.",
                               options=[{"action": "update_existing", "label": f"Update '{existing.name}' instead"}]))
        if p.action == "update":
            if existing is None:
                out.append(finding("lifecycle", "error", "not_found", f"{KIND_LABELS.get(p.kind, p.kind)} '{p.key}' does not exist, so it cannot be updated"))
            elif existing.status in ("retired", "inactive", "superseded") and p.kind not in STAGED_KINDS:
                out.append(finding("lifecycle", "warning", "updating_retired", f"'{p.key}' is {existing.status}; a new version would bring it back into use",
                                   related=[rel(existing)]))
            if p.kind in STAGED_KINDS:
                out.append(finding("lifecycle", "info", "staged_change", "ontology changes are staged in this change set and applied only when an "
                                   "approver publishes it"))
        if p.kind not in STAGED_KINDS:
            for v in self.idx.versions.get(f"{p.registry_kind}:{p.key}", []):
                if v.version == p.artifact_version:
                    continue
                if v.status == "rejected" or (v.status == "draft" and v.extra.get("created_by") == getattr(self.actor, "user", None)
                                              and (v.extra.get("change_note") or "").startswith("Knowledge Manager")):
                    out.append(finding("lifecycle", "info", "reworks_version", f"drafting reworks the {v.status} v{v.version} of '{p.key}' "
                                       "instead of opening a competing version", related=[rel(v)]))
                    break
                if v.status in ("draft", "in_review", "approved"):
                    guide = {"in_review": f"v{v.version} is awaiting approval. An approver can approve it (then this change becomes the next version) "
                                          "or reject it (then this change reworks it). Two versions must not compete for the same record.",
                             "approved": f"v{v.version} is approved but not yet published. Publish or reject it first."}.get(
                        v.status, "Edit that draft, or ask its author to withdraw it, so two drafts do not compete.")
                    out.append(finding("lifecycle", "error", "open_version",
                                       f"'{p.key}' already has an unpublished v{v.version} ({v.status}, by {v.extra.get('created_by')})",
                                       related=[rel(v)], guidance=guide))
                    break
        for rk, keys in p.refs.items():
            for k in keys:
                if rk == "table" or self._sibling(rk, k):
                    continue
                t = self.idx._resolve(rk, k)
                if t is None or rk in ("ontology_attribute",):
                    continue
                if t.status in ("retired", "inactive", "superseded"):
                    out.append(finding("lifecycle", "error", "references_retired", f"references {KIND_LABELS.get(t.kind, t.kind).lower()} '{k}', which is {t.status}",
                                       related=[rel(t)], guidance="Reference its current replacement or restore it first."))
                elif t.is_expired:
                    out.append(finding("lifecycle", "error", "references_expired", f"references '{k}', whose effective period ended on {t.effective_to}",
                                       related=[rel(t)]))
                elif t.status != "published":
                    out.append(finding("lifecycle", "warning", "references_unpublished",
                                       f"references {KIND_LABELS.get(t.kind, t.kind).lower()} '{k}', which is {t.status} (not approved and published)",
                                       related=[rel(t)], guidance="Agents only use published knowledge: this works once that record is published."))
        if self.actor is not None and not self.actor.can_author():
            out.append(finding("lifecycle", "error", "not_permitted", f"role '{self.actor.role}' cannot create or modify governed knowledge",
                               guidance="An admin or SME must author this change."))
        if p.kind == "security_context" and (p.spec or {}).get("sample"):
            out.append(finding("lifecycle", "warning", "sample_content", "marked as sample content: not enterprise policy until an SME confirms it"))
        return out

    @staticmethod
    def _staged_key(p: Proposal) -> str:
        if p.kind == "ontology_attribute":
            return f"{p.spec.get('entity')}.{p.spec.get('name')}"
        return p.key

    # ------------------------------------------------------------------ duplicates
    COMPARABLE = {
        "security_context": ("security_context", "glossary_term"), "glossary_term": ("glossary_term", "security_context"),
        "metric": ("metric",), "capability": ("capability", "capability_revision"), "capability_revision": ("capability", "capability_revision"),
        "playbook": ("playbook", "playbook_revision"), "playbook_revision": ("playbook", "playbook_revision"),
        "query_template": ("query_template",), "data_source": ("data_source",), "policy": ("policy",), "output_schema": ("output_schema",),
        "ontology_entity": ("ontology_entity",), "ontology_relationship": ("ontology_relationship",), "ontology_attribute": ("ontology_attribute",),
    }

    def _candidates(self, p: Proposal) -> list[Record]:
        kinds = self.COMPARABLE.get(p.kind, (p.kind,))
        return [r for r in self.idx.records if r.kind in kinds and not (live_kind(r.kind) == live_kind(p.kind) and r.key == p.key)
                and r.status not in ("superseded", "rejected", "retired", "inactive")
                and (not p.domain or not r.domain or r.domain in (p.domain, "shared", "cross_domain") or p.domain in ("shared", "cross_domain"))]

    def _duplicates(self, p: Proposal) -> list[dict[str, Any]]:
        out = []
        pname = norm_name(p.name)
        psyn = {norm_name(s) for s in (p.spec or {}).get("synonyms") or []} | {pname}
        if p.kind == "security_context" and (p.spec or {}).get("classification", {}).get("term"):
            psyn.add(norm_name(p.spec["classification"]["term"]))
        same_concept_kinds = {"security_context", "glossary_term"}
        for r in self._candidates(p):
            rnames = {norm_name(r.name)} | {norm_name(s) for s in r.synonyms}
            exact = bool(psyn & rnames)
            sim = self.idx.similarity(p.text(), r.text())
            name_sim = self.idx.similarity(p.name, r.name)
            same_kind = live_kind(r.kind) == live_kind(p.kind)
            if p.kind == "metric" and r.kind == "metric" and _formula(p.spec) and _formula(p.spec) == _formula(r.spec):
                out.append(finding("duplicate", "error", "identical_formula", f"'{r.name}' already computes exactly this formula", related=[rel(r)],
                                   guidance="Reuse the existing metric, or extend it with a dimension or filter.",
                                   options=[{"action": "reuse", "label": f"Reuse '{r.name}'"}, {"action": "extend_existing", "label": f"Extend '{r.name}'"}]))
                continue
            if p.kind == "ontology_entity" and r.kind == "ontology_entity" and (r.spec.get("source_table") or "").lower() == ((p.spec or {}).get("source_table") or "").lower():
                out.append(finding("duplicate", "error", "same_source_table", f"entity '{r.name}' already maps {r.spec.get('source_table')}", related=[rel(r)],
                                   guidance="Add synonyms or attributes to the existing entity instead."))
                continue
            if p.kind == "ontology_attribute" and r.kind == "ontology_attribute" and r.spec.get("entity") == (p.spec or {}).get("entity") \
                    and (r.spec.get("column") or "").lower() == ((p.spec or {}).get("column") or (p.spec or {}).get("name") or "").lower():
                out.append(finding("duplicate", "error", "same_column", f"'{r.key}' already maps this column", related=[rel(r)]))
                continue
            if p.kind in ("playbook", "playbook_revision") and same_kind:
                a, b = _step_signature((p.spec or {}).get("steps")), _step_signature(r.spec.get("steps"))
                if a and b and len(a & b) / len(a | b) >= 0.75:
                    out.append(finding("duplicate", "warning", "similar_playbook", f"playbook '{r.name}' runs largely the same steps "
                                       f"({len(a & b)} of {len(a | b)} shared)", related=[rel(r)],
                                       guidance="Consider consolidating: extend the existing playbook with the extra steps.",
                                       options=[{"action": "extend_existing", "label": f"Extend '{r.name}'"},
                                                {"action": "create_distinct", "label": "Keep a separate playbook"}]))
                    continue
            if exact and same_kind:
                out.append(finding("duplicate", "error", "same_name", f"{KIND_LABELS.get(r.kind, r.kind)} '{r.name}' already uses this name", related=[rel(r)],
                                   guidance="Update the existing record, or give this one a distinct, scoped name.",
                                   options=[{"action": "extend_existing", "label": f"Extend '{r.name}'"},
                                            {"action": "create_distinct", "label": "Create a distinct, scoped record"}]))
            elif exact and {p.kind, r.kind} <= same_concept_kinds:
                pass  # handled as a semantic comparison in _conflicts
            elif same_kind and (sim >= 0.6 or name_sim >= 0.66):
                out.append(finding("duplicate", "warning", "similar_record",
                                   f"possible overlap with {KIND_LABELS.get(r.kind, r.kind).lower()} '{r.name}' (similarity {max(sim, name_sim):.2f})",
                                   related=[rel(r)], guidance=f"'{r.name}': {(r.description or r.spec.get('definition') or '')[:200]}. Extend it, or "
                                   "make the difference explicit in the name and definition.",
                                   options=[{"action": "extend_existing", "label": f"Extend '{r.name}'"},
                                            {"action": "create_distinct", "label": "Create a clearly differentiated record"}]))
        return out

    # ------------------------------------------------------------------ semantic conflicts
    def _conflicts(self, p: Proposal) -> list[dict[str, Any]]:
        out = []
        sp = p.spec or {}
        concept = {norm_name(p.name)} | ({norm_name(sp["classification"].get("term", ""))} if isinstance(sp.get("classification"), dict) else set())
        concept.discard("")
        for r in self._candidates(p):
            rnames = {norm_name(r.name)} | {norm_name(s) for s in r.synonyms}
            same_concept = bool(concept & rnames) or (p.provides and set(p.provides) & set(r.provides))
            if not same_concept:
                continue
            if p.kind in ("security_context", "glossary_term") and r.kind in ("security_context", "glossary_term"):
                mine, theirs = self._criteria_attrs(p.kind, sp), self._criteria_attrs(r.kind, r.spec)
                rdef = r.spec.get("definition") or r.description
                differs = (mine and theirs and mine != theirs) or (not mine or not theirs) and self.idx.similarity(sp.get("definition", ""), rdef) < 0.5
                approved = r.status == "published"
                if differs:
                    sev = "error" if approved and r.kind == p.kind else "warning"
                    basis = f" It is based on {', '.join(sorted(theirs))}" if theirs else ""
                    yours = f"; yours uses {', '.join(sorted(mine))}" if mine else ""
                    out.append(finding("semantic_conflict", sev, "conflicting_definition",
                                       f"'{r.name}' is already defined ({r.status} {KIND_LABELS.get(r.kind, r.kind).lower()}): \"{_short(rdef)}\".{basis}{yours}.",
                                       related=[rel(r)],
                                       guidance="Two different meanings for the same term make agents' answers inconsistent. Extend the existing "
                                                "definition, revise it through a new version, or scope yours distinctly (for example a "
                                                "risk-elevating factor or a domain-specific variant with its own name).",
                                       options=[{"action": "extend_existing", "label": f"Extend '{r.name}' with the new criteria"},
                                                {"action": "revise_existing", "label": f"Revise '{r.name}' (new version for approval)"},
                                                {"action": "create_distinct", "label": "Create a distinct, scoped definition"}]))
                elif approved:
                    out.append(finding("duplicate", "warning", "equivalent_definition", f"'{r.name}' already defines this concept the same way",
                                       related=[rel(r)], guidance="Reference the existing definition instead of repeating it.",
                                       options=[{"action": "reuse", "label": f"Reuse '{r.name}'"}]))
            elif p.kind == "metric" and r.kind == "metric":
                if _formula(sp) and _formula(r.spec) and _formula(sp) != _formula(r.spec):
                    out.append(finding("semantic_conflict", "error" if r.status == "published" else "warning", "conflicting_formula",
                                       f"metric '{r.name}' has the same name but a different formula", related=[rel(r)],
                                       guidance="Revise the existing metric through a new version, or rename this one to say how it differs.",
                                       options=[{"action": "revise_existing", "label": f"Revise '{r.name}'"},
                                                {"action": "create_distinct", "label": "Rename and differentiate"}]))
            elif p.kind == "ontology_relationship" and r.kind == "ontology_relationship":
                if r.spec.get("cardinality") != sp.get("cardinality"):
                    out.append(finding("semantic_conflict", "error", "conflicting_cardinality",
                                       f"'{r.key}' reads this relationship as {r.spec.get('cardinality')}, not {sp.get('cardinality')}", related=[rel(r)]))
            thr_a, thr_b = _thresholds(p.text() + " " + str(sp.get("definition", ""))), _thresholds(r.text())
            clash = {u: (thr_a[u], thr_b[u]) for u in thr_a.keys() & thr_b.keys() if thr_a[u] != thr_b[u]}
            if clash:
                u, (a, b) = next(iter(clash.items()))
                out.append(finding("semantic_conflict", "warning", "conflicting_threshold", f"'{r.name}' uses {b:g} {u} where this uses {a:g} {u}",
                                   related=[rel(r)], guidance="Align the thresholds, or document why they differ."))
        return out

    def _criteria_attrs(self, kind: str, spec: dict[str, Any]) -> set[str]:
        """Attributes a definition classifies on: from structured conditions, or named in a glossary definition."""
        if kind == "security_context":
            return {r.get("attribute") for r in _leaf(spec.get("conditions")) if r.get("attribute")} | \
                   {f"is {r['classification']}" for r in _leaf(spec.get("conditions")) if r.get("classification")}
        text = f" {(spec.get('definition') or '').lower()} {(spec.get('context') or '').lower()} "
        out = set()
        for ent in spec.get("related_entities") or []:
            e = self.idx.entity(ent)
            for a in (e.spec.get("attributes") if e else []) or []:
                words = [a["name"].replace("_", " "), a["name"].replace("_", "-"), *[s.lower() for s in a.get("synonyms") or []]]
                if any(f" {w} " in text or f" {w}," in text or f" {w}." in text for w in words if w):
                    out.add(a["name"])
        return out

    # ------------------------------------------------------------------ LLM (advisory only)
    def _llm_semantic(self, p: Proposal) -> list[dict[str, Any]]:
        cands = self.idx.search(p.text(), kinds=list(self.COMPARABLE.get(p.kind, (p.kind,))), limit=6, min_score=0.1)
        cands = [c for c in cands if c["key"] != p.key]
        if not cands:
            return []
        try:
            judged = self.llm.semantic_review(p, cands)
        except Exception:
            return []
        out = []
        for j in judged:
            if j.get("relation") not in ("duplicate", "conflict", "overlap"):
                continue
            r = self.idx.find(j.get("kind", ""), j.get("key", ""))
            out.append(finding("duplicate" if j["relation"] in ("duplicate", "overlap") else "semantic_conflict", "warning", f"llm_{j['relation']}",
                               j.get("explanation", "")[:400], related=[rel(r)] if r else [], source="llm",
                               guidance="AI-assessed; confirm against the referenced record before acting."))
        return out

    # ------------------------------------------------------------------ reuse / retire
    def _verify_existing(self, p: Proposal) -> list[dict[str, Any]]:
        r = self.idx.find(p.kind, p.key) if p.kind not in STAGED_KINDS else self.idx.get(p.kind, self._staged_key(p))
        if r is None:
            if self._sibling(p.kind, p.key):
                return [finding("dependency", "info", "resolved_in_change_set", f"'{p.key}' is created in this change set", item=p.key)]
            return [finding("dependency", "error", "missing_reused", f"{KIND_LABELS.get(p.kind, p.kind)} '{p.key}' does not exist", item=p.key)]
        out = []
        if r.status != "published":
            out.append(finding("lifecycle", "warning" if r.status in ("draft", "in_review", "approved") else "error", "reused_not_published",
                               f"'{r.name}' is {r.status}: agents do not use it until it is published", related=[rel(r)], item=p.key))
        if r.is_expired:
            out.append(finding("lifecycle", "error", "reused_expired", f"'{r.name}' expired on {r.effective_to}", related=[rel(r)], item=p.key))
        for d in self.idx.dependencies(r.kind, r.key)["uses"]:
            if not d["exists"]:
                out.append(finding("dependency", "warning", "reused_has_gap", f"'{r.name}' references {d['kind']} '{d['key']}', which does not exist",
                                   related=[rel(r)], item=p.key))
        return out or [finding("dependency", "info", "reused_ok", f"'{r.name}' exists and is published", related=[rel(r)], item=p.key)]

    def _retire(self, p: Proposal) -> list[dict[str, Any]]:
        r = self.idx.find(p.kind, p.key)
        if r is None:
            return [finding("lifecycle", "error", "not_found", f"'{p.key}' does not exist", item=p.key)]
        users = [u for u in self.idx.dependencies(r.kind, r.key)["used_by"] if u["status"] == "published"]
        out = [finding("lifecycle", "info", "retire", f"retiring '{r.name}' stops agents from using it; it stays in the history", item=p.key)]
        if users:
            out.append(finding("dependency", "error", "still_used", f"'{r.name}' is used by {len(users)} published record(s): "
                               + ", ".join(f"{u['kind']} '{u['key']}'" for u in users[:5]), item=p.key,
                               guidance="Update those records first, or retire them in the same change set."))
        return out


# ----------------------------------------------------------------------------- helpers
def _leaf(cond: Any):
    if not isinstance(cond, dict):
        return
    if "rules" in cond:
        for r in cond.get("rules") or []:
            yield from _leaf(r)
    else:
        yield cond


def _formula(spec: dict[str, Any]) -> str:
    sp = spec or {}
    if not sp.get("value"):
        return ""
    return re.sub(r"\s+", " ", f"{sp.get('value')}|{sp.get('from')}|{sp.get('where') or ''}".lower()).strip()


def _step_signature(steps: Any) -> set[str]:
    out = set()
    for s in steps or []:
        out.add(f"{s.get('type')}:{s.get('function') or s.get('query_key') or s.get('metric_key') or s.get('relationship') or s.get('id')}")
    return out


def _thresholds(text: str) -> dict[str, float]:
    out = {}
    for n, unit in _NUM.findall(text or ""):
        u = {"%": "percent", "d": "days", "day": "days", "hour": "hours"}.get(unit.lower(), unit.lower())
        u = u if u.endswith("s") or u == "percent" else u + "s"
        out.setdefault(u, float(n))
    return out


def _short(s: str, n: int = 220) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _dedupe(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen, out = set(), []
    for f in findings:
        k = (f["dimension"], f["code"], f["message"])
        if k not in seen:
            seen.add(k)
            out.append(f)
    order = {"error": 0, "warning": 1, "info": 2}
    return sorted(out, key=lambda f: (order.get(f["severity"], 3), list(DIMENSIONS).index(f["dimension"]) if f["dimension"] in DIMENSIONS else 9))


def summarize(findings: list[dict[str, Any]]) -> dict[str, Any]:
    by_dim = {d: {"error": 0, "warning": 0, "info": 0} for d in DIMENSIONS}
    for f in findings:
        by_dim.setdefault(f["dimension"], {"error": 0, "warning": 0, "info": 0})[f["severity"]] += 1
    errors = sum(v["error"] for v in by_dim.values())
    return {"ok": errors == 0, "errors": errors, "warnings": sum(v["warning"] for v in by_dim.values()),
            "by_dimension": by_dim, "blocking": [f for f in findings if f["severity"] == "error"][:20]}


def blocking_conflicts(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Errors that need the user's decision before drafting (duplicates and conflicts with approved knowledge)."""
    return [f for f in findings if f["severity"] == "error" and f["dimension"] in ("duplicate", "semantic_conflict")]


def tables_ok(sql: str) -> list[str]:
    return tables_in(sql)


def word_overlap(a: str, b: str) -> float:
    ta, tb = set(tokens(a)), set(tokens(b))
    return len(ta & tb) / max(len(ta | tb), 1)
