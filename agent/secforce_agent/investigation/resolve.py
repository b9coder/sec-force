"""Which signal (or signals) a follow-up question refers to.

A conversation can hold several signals (from one analysis or several, and child signals found while investigating).
The user may come back to any of them in any order, so the latest answer is not assumed to be the reference:

  * an explicit signal (the Investigate action, its title, "signal 2", "the second finding") wins;
  * otherwise the nouns the question uses for the signal's entities ("these applications", "the five components",
    "those servers") pick the signals about that entity; the count ("the two applications") and entity names narrow it;
  * a bare pronoun ("why are they slow?", "compare them") continues the branch the user is in;
  * nouns without a determiner ("which components ...") are what the user wants to pivot *to*, not a reference;
  * when a reference fits several signals equally, the agent asks which one instead of guessing.

Returns None when the question is not about any signal, so the normal analysis pipeline handles it.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_agent.investigation import catalog as cat
from secforce_shared.models import Insight, Investigation

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "both": 2}
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10}
STRONG = r"these|those|this|that|both|affected|flagged|identified|same|above|slow|problem|problematic|underperforming|\d+|" + "|".join(NUMBERS)
PRONOUN = re.compile(r"\b(these|those|them|they|their|it|its|this one|that one|the same ones?)\b")
CONTINUE = re.compile(r"^\s*(and |now |also |ok(ay)?,? |so )?(why|how|what about|what else|compare|which|is |are |do |does |did |can |tell me more|more |"
                      r"drill|dig|go deeper|explain|show (me )?(the )?(supporting|evidence|records|trend|history)|break|any )")
NEW_SCOPE = re.compile(r"\b(across (the |our )?(enterprise|organi[sz]ation|estate|company)|enterprise[- ]wide|company[- ]wide|start (over|again|afresh)|"
                       r"new (analysis|question)|instead|in general|overall estate)\b")
SIGNAL_WORD = re.compile(r"\b(signal|finding|insight)s?\b")
INVESTIGATE = re.compile(r"\b(investigate|tell me (more|about)|drill|dig|explain|what('s| is) (happening|going on)|look into|deeper|details?)\b")


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9#' ]", " ", (t or "").lower())).strip()


def conversation_signals(db: Session, onto, conversation_id: str | None) -> list[dict[str, Any]]:
    """The signals shown in this conversation, oldest first, each with its entity key, nouns and entities."""
    if not conversation_id:
        return []
    rows = db.execute(select(Insight, Investigation.started_at, Investigation.mode).join(Investigation, Investigation.id == Insight.investigation_id)
                      .where(Investigation.conversation_id == conversation_id).order_by(Investigation.started_at, Insight.created_at)).all()
    out, per_inv = [], {}
    for ins, _, mode in rows:
        p = ins.payload or {}
        per_inv[ins.investigation_id] = per_inv.get(ins.investigation_id, 0) + 1
        ent = cat.signal_entity(db, onto, {**p, "capability_id": ins.capability_id})
        out.append({"id": ins.id, "title": ins.title, "classification": ins.classification, "capability_id": ins.capability_id, "domain": ins.domain,
                    "investigation_id": ins.investigation_id, "position": per_inv[ins.investigation_id], "mode": mode, "parent_id": ins.parent_id,
                    "entity": ent, "severity": ins.severity})
    return out


def _mentions(q: str, nouns: set[str]) -> list[tuple[str, int, int, int | None]]:
    """(noun, position, strength, count) for each mention: 2 = demonstrative or count before it, 1 = 'the', 0 = bare."""
    out = []
    for n in sorted(nouns, key=len, reverse=True):
        for m in re.finditer(rf"\b{re.escape(n)}\b", q):
            if any(m.start() >= s and m.start() < s + len(nn) for nn, s, _, _ in out):
                continue  # part of a longer noun already matched ("application owner")
            before = q[max(0, m.start() - 40):m.start()].split()[-3:]
            strength, count = 0, None
            for w in before:
                if re.fullmatch(STRONG, w):
                    strength = 2
                    if w.isdigit():
                        count = int(w)
                    elif w in NUMBERS:
                        count = NUMBERS[w]
                elif w in ("the", "our", "its", "their") and strength < 1:
                    strength = 1
            out.append((n, m.start(), strength, count))
    return out


def _named(q: str, s: dict[str, Any]) -> int:
    return sum(1 for nm in s["entity"]["names"].values() if len(nm) >= 4 and re.search(rf"\b{re.escape(nm.lower())}\b", q))


def resolve(db: Session, onto, question: str, context: dict[str, Any] | None, *, signals: list[dict[str, Any]] | None = None,
            target_keys: dict[str, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """{signals: [...], targets: [entity keys], reason} or {clarify: question, options: [...]} or None (not about a signal)."""
    ctx = context or {}
    inv_ctx = ctx.get("investigation") or {}
    sigs = signals if signals is not None else conversation_signals(db, onto, ctx.get("conversation_id"))
    explicit = ctx.get("signal_id")
    by_id = {s["id"]: s for s in sigs}
    if explicit and explicit not in by_id:  # investigating a signal from another conversation or the signal list
        from secforce_shared.models import Insight as _I

        ins = db.get(_I, explicit)
        if ins is not None:
            p = ins.payload or {}
            s = {"id": ins.id, "title": ins.title, "classification": ins.classification, "capability_id": ins.capability_id, "domain": ins.domain,
                 "investigation_id": ins.investigation_id, "position": 1, "mode": None, "parent_id": ins.parent_id, "severity": ins.severity,
                 "entity": cat.signal_entity(db, onto, {**p, "capability_id": ins.capability_id})}
            sigs, by_id = sigs + [s], {**by_id, s["id"]: s}
    if not sigs:
        return None
    q = _norm(question)
    active = by_id.get(inv_ctx.get("active_signal_id"))
    latest_kind = inv_ctx.get("latest")  # analysis | drilldown | views | records | other
    targets_all = target_keys or {}

    def done(chosen: list[dict[str, Any]], reason: str, targets: list[str] | None = None) -> dict[str, Any]:
        return {"signals": chosen, "targets": targets or [], "reason": reason, "candidates": sigs}

    if explicit and explicit in by_id:
        return done([by_id[explicit]], "selected", _targets(q, [by_id[explicit]], targets_all))
    for s in sigs:  # the title quoted back (suggested questions and clarification options use it)
        t = _norm(s["title"])
        if len(t) > 12 and t in q:
            return done([s], "named by its title", _targets(q, [s], targets_all))
    m = re.search(r"\b(signal|finding|insight)\s*#?\s*(\d+)\b", q) or re.search(r"#(\d+)\b", q)
    o = re.search(r"\b(" + "|".join(ORDINALS) + r")\s+(signal|finding|insight)\b", q)
    if m or o:
        n = int(m.groups()[-1]) if m else ORDINALS[o.group(1)]
        latest_inv = next((s["investigation_id"] for s in reversed(sigs) if s["mode"] != "drilldown"), sigs[-1]["investigation_id"])
        pick = [s for s in sigs if s["investigation_id"] == latest_inv and s["position"] == n]
        if pick:
            return done(pick, f"signal {n} of the latest analysis", _targets(q, pick, targets_all))
    if NEW_SCOPE.search(q):
        return None
    if latest_kind in ("views", "records") and not SIGNAL_WORD.search(q) and not (INVESTIGATE.search(q) and any(_named(q, s) for s in sigs)):
        # "these" refers to what is on screen now, handled by the exploration and working-set flows; "tell me more about
        # Risk Service" names a signal's entity and is still about that signal
        return None

    # nouns for the signals' entities, grouped by entity key
    groups: dict[str, list[dict[str, Any]]] = {}
    for s in sigs:
        if s["entity"]["ids"] and s["classification"] != "hypothesis" or s["entity"]["ids"] and s["parent_id"]:
            groups.setdefault(s["entity"]["key"], []).append(s)
    nouns = {k: set().union(*(s["entity"]["nouns"] for s in v)) for k, v in groups.items()}
    ments = {k: _mentions(q, ns) for k, ns in nouns.items()}
    referenced = {k: ms for k, ms in ments.items() if any(st >= 1 for _, _, st, _ in ms)}
    if not referenced and INVESTIGATE.search(q):
        bare = {k: ms for k, ms in ments.items() if ms}
        if len(bare) == 1:
            referenced = bare
    chosen, ambiguous = [], []
    for k, ms in referenced.items():
        cands = groups[k]
        count = next((c for _, _, _, c in ms if c), None)
        pick = cands
        if len(pick) > 1 and count:
            pick = [s for s in pick if len(s["entity"]["ids"]) == count] or pick
        if len(pick) > 1:
            named = [s for s in pick if _named(q, s)]
            pick = named or pick
        if len(pick) > 1:  # a signal found while investigating another stands behind its parent unless named
            ids = {s["id"] for s in pick}
            pick = [s for s in pick if s["parent_id"] not in ids] or pick
        if len(pick) > 1 and active is not None and active in pick:
            pick = [active]
        if len(pick) > 1:  # the latest analysis' signal, when only one of them is from it
            latest_inv = sigs[-1]["investigation_id"]
            recent = [s for s in pick if s["investigation_id"] == latest_inv]
            pick = recent if len(recent) == 1 else pick
        if len(pick) == 1:
            chosen.append(pick[0])
        else:
            ambiguous.append((k, pick))
    if not chosen and not ambiguous:  # entity names alone ("what about Advisor API?") pick the signals that contain them
        named = [s for s in sigs if _named(q, s)]
        if len(named) == 1:
            chosen = named
        elif len(named) > 1 and active in named:
            chosen = [active]
        elif len(named) > 1:  # the most recent analysis' signal, when only one of them is from it
            recent = [s for s in named if s["investigation_id"] == named[-1]["investigation_id"]]
            chosen = recent if len(recent) == 1 else []
    if ambiguous:
        opts = [s for _, ss in ambiguous for s in ss]
        return {"clarify": _clarify_text(opts), "options": opts, "candidates": sigs}
    if chosen:
        return done(chosen, "referenced by " + ", ".join(sorted({s["entity"]["label"] for s in chosen})), _targets(q, chosen, targets_all))
    if PRONOUN.search(q) or CONTINUE.search(q):
        if active is not None and latest_kind in (None, "drilldown", "analysis"):
            return done([active], "continues the current investigation", _targets(q, [active], targets_all))
        investigable = [s for s in sigs if s["entity"]["ids"] and s["mode"] != "drilldown" and s["classification"] != "hypothesis"]
        if PRONOUN.search(q) and latest_kind == "analysis" and len(investigable) > 1 and (INVESTIGATE.search(q) or SIGNAL_WORD.search(q)):
            return {"clarify": _clarify_text(investigable), "options": investigable, "candidates": sigs}
    return None


def _targets(q: str, chosen: list[dict[str, Any]], target_keys: dict[str, dict[str, Any]]) -> list[str]:
    """Entity keys named without a determiner ("which components and servers ..."): what to pivot to."""
    own = {s["entity"]["key"] for s in chosen}
    out = []
    for k, d in target_keys.items():
        if k in own:
            continue
        ms = _mentions(q, d["nouns"])
        if ms and any(st == 0 or st == 1 for _, _, st, _ in ms):
            out.append(k)
    return out


def _clarify_text(options: list[dict[str, Any]]) -> str:
    lines = [f"{i}. {s['title']} ({len(s['entity']['ids'])} {cat.plural(s['entity']['label'])})" for i, s in enumerate(options, 1)]
    return "Which signal do you mean? Several fit your question:\n\n" + "\n".join(lines) + "\n\nPick one below, or name it in your question."
