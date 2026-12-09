"""The ontology's relationship graph and the named record conditions: metadata only, nothing here reads security data.

Used by the agent (planning data requests and drill-downs) and by the data service's query engine (secforce_mcp.engine),
which owns everything that reads records.
"""
from __future__ import annotations

import re
from collections import deque
from typing import Any

from secforce_shared.ontology.service import OntologyService

MAX_HOPS = 3
MAX_IDS = 5000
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


def _plural(name: str) -> str:
    n = name.lower()
    return n[:-1] + "ies" if n.endswith("y") and not n.endswith(("ay", "ey", "oy")) else n + ("es" if n.endswith(("s", "x")) else "s")


# public names
graph, path, neighbourhood, plural = _graph, _path, _neighbourhood, _plural
