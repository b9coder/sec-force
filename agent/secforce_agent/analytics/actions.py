"""Actions catalog: propose governed, SME-published actions for the outcomes a signal shows.

An action (registry kind `action`, Admin → Actions Catalog) says what can be done about a kind of record and when:

    when:      which signals it applies to (capabilities, analytical perspectives, minimum severity) and a condition on
               each evidence row (e.g. `kev_listed == 1 and internet_facing == 1`); the rows that meet it are the targets
    exclude:   rows that must never get the action (e.g. accepted risks)
    template:  the proposal, rendered per target row ({cve_id}, {application}, {due_in_days}…)
    governance: owner role, approval needed, due in days, effort, priority

Actions are proposals only: nothing is executed or sent. Only published versions are used, and each proposal names
the action's key and version, why it matched and which records it targets.
"""
from __future__ import annotations

import logging
from typing import Any

from secforce_agent.analytics.expressions import ExpressionError, evaluate, render

log = logging.getLogger(__name__)

SEVERITY = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
MAX_PER_SIGNAL = 3


def published_actions(db) -> list[dict[str, Any]]:
    from secforce_shared.studio import registry

    try:
        arts = registry.published_all(db, "action")
    except Exception as e:  # the catalog is optional: signals keep their capability's own recommendation
        log.warning("actions catalog unavailable: %s", str(e).splitlines()[0][:200])
        return []
    return [{"key": a.key, "version": a.version, "name": a.name, "domain": a.domain, "description": a.description or "", **(a.spec or {})}
            for a in arts]


def _applies(action: dict[str, Any], sig: dict[str, Any], cap: dict[str, Any]) -> str | None:
    """Why the action applies to this signal (before looking at rows), or None."""
    w = action.get("when") or {}
    if action.get("domain") and action["domain"] not in ("shared", cap.get("domain")):
        return None
    reasons = []
    if w.get("capabilities"):
        if cap.get("id") not in w["capabilities"]:
            return None
        reasons.append(f"capability {cap['id']}")
    if w.get("analytics_types"):
        t = sig.get("analytics_type") or cap.get("analytics_type") or "descriptive"
        if t not in w["analytics_types"]:
            return None
        reasons.append(f"{t} signal")
    if w.get("min_severity"):
        if SEVERITY.get(str(sig.get("severity")), 0) < SEVERITY.get(w["min_severity"], 0):
            return None
        reasons.append(f"severity {sig.get('severity')} (at least {w['min_severity']})")
    return "; ".join(reasons) or f"{cap.get('domain')} signal"


def _rows_meeting(expr: str | None, rows: list[dict[str, Any]], extra: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Rows for which the condition holds; None when the rows do not carry the columns it needs (not applicable)."""
    if not expr:
        return list(rows)
    out = []
    for r in rows:
        try:
            if evaluate(expr, {**extra, **r}):
                out.append(r)
        except KeyError:
            return None
        except (ExpressionError, TypeError, ValueError, ZeroDivisionError):
            continue
    return out


def propose(signals: list[dict[str, Any]], cap: dict[str, Any], catalog: list[dict[str, Any]]) -> None:
    """Attach `proposed_actions` to each signal whose outcome matches a published action."""
    if not catalog:
        return
    for sig in signals:
        if sig.get("kind") == "hypothesis":
            continue
        rows = (sig.get("evidence") or {}).get("rows") or []
        found = []
        for a in catalog:
            why = _applies(a, sig, cap)
            if why is None:
                continue
            w = a.get("when") or {}
            extra = {"severity_rank": SEVERITY.get(str(sig.get("severity")), 0)}
            targets = _rows_meeting(w.get("condition"), rows, extra)
            if targets is None:
                continue
            if a.get("exclude"):
                excluded = _rows_meeting(a["exclude"], targets, extra) or []
                ids = {id(r) for r in excluded}
                targets = [r for r in targets if id(r) not in ids]
            if len(targets) < int(w.get("min_matches", 1)):
                continue
            n = int(a.get("max_targets", 5))
            names = {"due_in_days": a.get("due_in_days"), "count": len(targets), "title": sig.get("title")}
            items = [render(a.get("template") or a["name"], {**names, **r}) for r in targets[:n]]
            cond = f"{len(targets)} of {len(rows)} evidence record(s) meet '{w['condition']}'" if w.get("condition") else f"{len(targets)} evidence record(s)"
            score = float(a.get("priority", 50)) + 2 * SEVERITY.get(str(sig.get("severity")), 0) + min(len(targets), 10) / 10
            found.append((score, {
                "key": a["key"], "version": a.get("version"), "name": a["name"], "type": a.get("action_type", "remediate"),
                "applies_to": a.get("applies_to"), "proposals": items, "more": max(0, len(targets) - n), "targets": len(targets),
                "why": f"{why}; {cond}", "rationale": a.get("rationale", ""), "owner_role": a.get("owner_role"),
                "approval": a.get("approval", "none"), "due_in_days": a.get("due_in_days"), "effort": a.get("effort"),
                "reversible": a.get("reversible", True)}))
        found.sort(key=lambda x: -x[0])
        if found:
            sig["proposed_actions"] = [x for _, x in found[:MAX_PER_SIGNAL]]
