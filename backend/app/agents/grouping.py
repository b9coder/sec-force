"""Grouping check: does the question ask for results *by* something the selected capabilities don't group by?

"Which components are taking longer to fix?" asks for one row per component. Capabilities that rank applications
answer a different question, however well their topic matches. This module finds the requested grouping
("which components", "by scanner", "per category") from the ontology's attributes and their synonyms, and tells
whether a capability groups by it (its declared ``dimensions`` or the column it ranks).

Only attributes are treated as groupings. Entity-level questions ("which applications", "which vendors") are what
capabilities are built around, so they keep the normal selection.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

# attributes that identify or describe a single record rather than group records
NOT_GROUPINGS = {"name", "title", "description", "summary", "hostname", "display_name", "email", "notes", "details"}
CUE = r"(?:which|what|by|per|each|every|across|for each|top(?:\s+(?:\d{1,2}|[a-z]+))?)"
# small words that may sit between the cue and the grouping ("which of our components", "by the scanner")
FILLER = r"(?:(?:the|our|of|these|those|its|their|all|different|individual|vulnerable|affected)\s+){0,3}"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("_", " ").replace("-", " ")).strip()


@dataclass
class Grouping:
    attribute: str  # entity.attribute, e.g. vulnerability.component
    entity: str
    domain: str
    table: str
    column: str
    label: str  # plain-English name, e.g. "component"
    terms: set[str] = field(default_factory=set)  # words that name it in a question / a capability's dimensions
    matched: str = ""  # the phrase found in the question

    def to_dict(self) -> dict[str, Any]:
        return {"attribute": self.attribute, "entity": self.entity, "domain": self.domain, "table": self.table, "column": self.column,
                "label": self.label, "matched": self.matched}


def vocabulary(entities: Iterable[Any]) -> list[Grouping]:
    """Groupable attributes: text attributes that the ontology marks important or gives synonyms to."""
    out = []
    for e in entities:
        for a in getattr(e, "attributes", []) or []:
            if a.is_primary_key or a.data_type != "string" or a.name in NOT_GROUPINGS:
                continue
            syn = [s for s in (a.synonyms or []) if s]
            if not syn and not a.is_important:
                continue
            base = _norm(a.name)
            label = base[:-3] if base.endswith(" id") else base
            terms = {base, label} | {_norm(s) for s in syn}
            out.append(Grouping(f"{e.key}.{a.name}", e.key, e.domain, e.source_table, a.column_name or a.name, label, terms))
    return out


def entity_words(entities: Iterable[Any]) -> set[str]:
    """Words that name an entity (vulnerability, vendors, app...), used to tell a grouping noun from an adjective."""
    out: set[str] = set()
    for e in entities:
        for w in [e.key, getattr(e, "name", "") or ""] + list(getattr(e, "synonyms", None) or []):
            if w:
                n = _norm(w)
                out |= {n, n + "s", n[:-1] + "ies" if n.endswith("y") else n + "es"}
    return out


def detect(question: str, vocab: list[Grouping], entity_terms: set[str] | None = None) -> Grouping | None:
    """The grouping a question asks for: a groupable term right after which / by / per / each / top N.

    A term followed by an entity word describes that entity instead ("which overdue vulnerabilities", "by critical
    vendors") and is not a grouping.
    """
    q = " " + _norm(question or "") + " "
    ents = entity_terms or set()
    best: tuple[int, int, Grouping, str] | None = None
    for g in vocab:
        for t in sorted(g.terms, key=len, reverse=True):
            if t.split()[-1] in ents:  # 'critical vendor' names an entity, not a grouping
                continue
            for m in re.finditer(rf"\b{CUE}\s+{FILLER}({re.escape(t)})s?\b", q):
                rest = q[m.end():].split()
                nxt = " ".join(rest[:2])
                if rest and (rest[0] in ents or nxt in ents):
                    continue
                if best is None or (m.start(1), -len(t)) < (best[0], best[1]):
                    best = (m.start(1), -len(t), g, m.group(1))
                break
    if not best:
        return None
    g = best[2]
    return Grouping(g.attribute, g.entity, g.domain, g.table, g.column, g.label, set(g.terms), matched=best[3])


def covers(capability: dict[str, Any], g: Grouping) -> bool:
    """A capability answers the grouping when it declares it as a dimension or ranks by its column."""
    dims = {_norm(d) for d in capability.get("dimensions") or []}
    id_col = _norm((capability.get("parameters") or {}).get("id_column") or "")
    return bool(dims & g.terms) or (id_col and id_col in {_norm(g.column), g.label})
