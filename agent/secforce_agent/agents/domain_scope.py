"""Domain-first scoping: which InfoSec domain(s) an answer may use.

Every interactive request is answered within the narrowest relevant domain (Vulnerability Management, Security
Operations, Third-Party Risk, IAM…). "Enterprise-wide" widens the *population* (every application, every vendor) but
never the *domain*. Another domain is brought in only when

  * the user asks for it explicitly ("cross-domain", "across domains", "correlate with …"),
  * the question itself names things that belong to more than one domain ("incidents connected to vulnerable servers"),
  * the user approves a recommendation the agent made ("Expand this analysis to Security Operations (SOC)"), or
  * a discovery / scheduled job is configured for several domains.

Follow-ups keep the previous answer's scope unless they name something outside it. The decision, and why, is part of
the plan the user sees.
"""
from __future__ import annotations

import re
from typing import Any

from secforce_shared.ontology.service import OntologyService, _stem, _tokens

CROSS = re.compile(r"\b(cross[- ]?domains?|across (all |the |our |security |every )?domains|all (security |infosec )?domains|multi[- ]domains?|"
                   r"other domains|every domain|holistic(ally)?|correlat\w* (across|between|with)|end[- ]to[- ]end view)\b")
EXPAND = re.compile(r"^\s*(please |can you |could you |now )?(expand|extend|broaden|widen|bring in|pull in|include|add)\b")

# synonyms too generic to say which domain a question is about ("signals", "events", "service", "host", "accounts"…)
GENERIC = {"signal", "event", "log", "action", "issue", "gap", "review", "audit", "group", "change", "service", "host", "system",
           "software", "case", "detection", "identity", "account", "control", "finding", "security finding", "exposure", "weakness",
           "fix", "owner", "observable", "analytic", "use case", "indicator", "agreement", "telemetry", "device", "provider",
           "safeguard", "employee", "machine", "infrastructure"}


def _phrases(onto: OntologyService) -> list[tuple[list[str], str, str, set[str]]]:
    """(stemmed tokens, domain, label, secondary domains) for every entity name and specific synonym."""
    out = []
    for e in onto.entities():
        for p in [e.name] + list(e.synonyms or []):
            toks = [_stem(t) for t in _tokens(p)]
            if toks and " ".join(toks) not in GENERIC:
                out.append((toks, e.domain, e.name, set(e.secondary_domains or [])))
    return out


def _domain_phrases(domains: list[dict[str, Any]]) -> list[tuple[list[str], str, str]]:
    extra = {"soc": ["soc", "security operations", "secops"], "third_party": ["tprm", "third party risk", "vendor risk", "supplier risk"],
             "vulnerability": ["vulnerability management", "vm domain"], "iam": ["iam", "identity and access", "identity access management"]}
    out = []
    for d in domains:
        names = {re.sub(r"\s*\(.*?\)", "", d["name"]).strip()} | set(extra.get(d["key"], []))
        names |= {m.lower() for m in re.findall(r"\(([^)]+)\)", d["name"])}
        for n in names:
            toks = [_stem(t) for t in _tokens(n)]
            if toks:
                out.append((toks, d["key"], d["name"]))
    return out


def mentions(onto: OntologyService, domains: list[dict[str, Any]], question: str) -> dict[str, list[str]]:
    """Domains the question names, with what named them: {"soc": ["Security Incident"], "vulnerability": ["Server"]}."""
    toks = [_stem(t) for t in _tokens(question)]
    used = [False] * len(toks)
    found: dict[str, list[str]] = {}
    cands = [(p, dom, label) for p, dom, label, _sec in _phrases(onto)] + _domain_phrases(domains)
    for p, dom, label in sorted(cands, key=lambda c: -len(c[0])):  # longest first: "remediation actions" is TPRM, not VM "remediation"
        n = len(p)
        for i in range(len(toks) - n + 1):
            if toks[i:i + n] == p and not any(used[i:i + n]):
                used[i:i + n] = [True] * n
                if label not in found.get(dom, []):
                    found.setdefault(dom, []).append(label)
    return found


def _secondary(onto: OntologyService) -> dict[str, set[str]]:
    """Entity label -> domains it also belongs to (business services belong to VM and TPRM)."""
    return {e.name: {e.domain} | set(e.secondary_domains or []) for e in onto.entities()}


def decide(onto: OntologyService, domains: list[dict[str, Any]], question: str, *, mode: str = "interactive",
           requested: list[str] | None = None, primary: str | None = None, previous: dict[str, Any] | None = None,
           expand: list[str] | None = None, llm_domains: list[str] | None = None) -> dict[str, Any]:
    """The domain scope for one request.

    Returns {mode: single|cross, primary, domains, requested_by, reason, mentioned, suggested}. `primary` is the domain of
    the question's subject when known (identify_domain resolves it).
    """
    enabled = [d["key"] for d in domains]
    names = {d["key"]: d["name"] for d in domains}
    q = (question or "").lower()
    named = mentions(onto, domains, question)
    belongs = _secondary(onto)
    prev = (previous or {}).get("domain_scope") or None

    def out(prim: str | None, doms: list[str], by: str, reason: str) -> dict[str, Any]:
        doms = [d for d in dict.fromkeys(([prim] if prim else []) + doms) if d in enabled]
        prim = prim if prim in enabled else (doms[0] if doms else None)
        sugg = [k for k in dict.fromkeys((llm_domains or []) + list(named)) if k in enabled and k not in doms]
        return {"mode": "cross" if len(doms) > 1 else "single", "primary": prim, "domains": doms, "requested_by": by, "reason": reason,
                "mentioned": named, "suggested": sugg, "names": {k: names.get(k, k) for k in doms + sugg}}

    if mode in ("discovery", "scheduled"):
        doms = list(requested or []) or enabled
        return out(doms[0] if doms else None, doms, "job",
                   f"{mode.capitalize()} run configured for {', '.join(names.get(d, d) for d in doms)}.")
    if expand:  # the user approved an expansion the agent recommended (or asked for one by name)
        base = list((prev or {}).get("domains") or ([primary] if primary else []))
        p0 = (prev or {}).get("primary") or primary
        return out(p0, base + list(expand), "user_approval",
                   f"You asked to expand the analysis to {', '.join(names.get(d, d) for d in expand)}; "
                   f"{names.get(p0, p0)} findings are correlated with {'them' if len(expand) > 1 else 'it'}.")
    if requested and len(requested) == 1 and not CROSS.search(q):
        return out(requested[0], [], "picker", f"{names.get(requested[0], requested[0])} was selected in the domain picker.")
    if CROSS.search(q):
        doms = [k for k in named if k in enabled] + [k for k in (llm_domains or []) if k in enabled]
        if len(set(doms) | ({primary} if primary else set())) < 2:
            doms = enabled
        return out(primary or (doms[0] if doms else None), doms, "question", "The question asks for cross-domain analysis.")
    # what the question names outside the subject's own domain (an entity shared with that domain does not count)
    others = sorted({d for d, labels in named.items() if d != primary and any(primary not in belongs.get(l, {d}) for l in labels)})
    if not primary and len(named) >= 2:
        primary = next(iter(named))
        others = [d for d in named if d != primary]
    if primary and others:
        what = "; ".join(f"{names.get(d, d)} ({', '.join(named[d][:2]).lower()})" for d in others)
        return out(primary, others, "question", f"The question names {what} as well as {names.get(primary, primary)}.")
    if prev and prev.get("domains"):
        inside = set(named) <= set(prev["domains"]) | ({primary} if primary else set())
        if not named or (inside and (not primary or primary in prev["domains"])):
            return {**out(prev.get("primary"), list(prev["domains"]), "follow_up",
                          "Follow-up: kept the previous answer's domain scope."), "mode": prev.get("mode", "single")}
    prim = primary or next(iter(named), None) or ((llm_domains or [None])[0]) or (enabled[0] if enabled else None)
    why = (f"Narrowest relevant domain: {names.get(prim, prim)}"
           + (f" (the question is about {', '.join(named.get(prim, [])[:2]).lower()})" if named.get(prim) else "")
           + ". Other domains are not used unless you ask for them.")
    return out(prim, [], "default", why)


def expansion(onto: OntologyService, domains: list[dict[str, Any]], question: str, previous: dict[str, Any] | None) -> list[str] | None:
    """Domains a message asks to add to the previous analysis ("Expand this analysis to Security Operations (SOC)")."""
    if not previous or not previous.get("question") or not EXPAND.search((question or "").lower()):
        return None
    prev_doms = set(((previous.get("domain_scope") or {}).get("domains")) or [])
    add = [d for d in mentions(onto, domains, question) if d not in prev_doms]
    if not add and CROSS.search(question.lower()):
        add = [s for s in ((previous.get("domain_scope") or {}).get("suggested") or [])]
    return add or None


def describe(scope: dict[str, Any] | None) -> str:
    """One line for plans, traces and answers."""
    if not scope:
        return ""
    names = scope.get("names") or {}
    doms = [names.get(d, d) for d in scope.get("domains") or []]
    if scope.get("mode") == "cross":
        return f"Cross-domain: {', '.join(doms)} (led by {names.get(scope.get('primary'), scope.get('primary'))}). {scope.get('reason', '')}"
    return f"Single domain: {doms[0] if doms else 'n/a'}. {scope.get('reason', '')}"
