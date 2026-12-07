"""The answer to a signal follow-up: observed facts, interpretations and hypotheses kept apart, with the evidence behind them.

Deterministic by design: every sentence is built from a measured value, a recorded criterion or a stored hypothesis, so
nothing is claimed that the data does not show, and associations between signals are never worded as causes.
"""
from __future__ import annotations

from typing import Any

from secforce_agent.investigation import catalog as cat

MAX_MEMBERS = 8  # members described one by one; the rest are listed in one line


def _f(v: Any, unit: str | None = None) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        x = float(v)
        if unit == "ratio":
            return f"{x * 100:.0f}%"
        s = f"{x:,.0f}" if abs(x) >= 100 or x == int(x) else f"{x:,.1f}"
        return s + (" days" if unit == "days" else "")
    return str(v)


def suggestions(state: dict[str, Any], rt: dict[str, Any]) -> list[str]:
    sig = state.get("signal") or {}
    if not sig:
        return []
    key, label = sig["entity"]["key"], sig["entity"]["label"]
    n = len(state.get("entities") or sig["entity"]["ids"])
    mode = (state.get("ask") or {}).get("mode")
    out = []
    if n >= 2 and mode != "compare":
        out.append(f"Compare the {n} {cat.plural(label)}")
    tkeys = cat.entity_keys(rt["ontology"], state.get("catalog") or [])
    linkable = [t for t in tkeys if t != key and any(t in m["dims"] and key in m["params"] for m in state.get("catalog") or [])]
    asked = set((state.get("ask") or {}).get("targets") or [])
    for t in [t for t in linkable if t not in asked][:2]:
        out.append(f"Which {cat.plural(tkeys[t]['label'])} are associated with these {cat.plural(label)}?")
    if mode != "trend" and not (state.get("ask") or {}).get("trend"):
        out.append(f"How is their remediation trending?")
    if mode != "records":
        out.append("Show the supporting records")
    if mode != "explain":
        out.append(f"Why were these {cat.plural(label)} flagged?")
    for o in (state.get("resolution") or {}).get("candidates") or []:
        if o["id"] != sig["id"] and o["mode"] != "drilldown" and o["entity"]["ids"] and o["classification"] != "hypothesis" and o["entity"]["key"] != key:
            k = len(o["entity"]["ids"])
            out.append(f"Now investigate the {k} {cat.plural(o['entity']['label']) if k != 1 else o['entity']['label']}")
            break
    return list(dict.fromkeys(out))[:5]


def compose(state: dict[str, Any], rt: dict[str, Any]) -> dict[str, Any]:
    if state.get("clarify"):
        c = state["clarify"]
        return {"narrative": c["text"], "sections": {"facts": [], "interpretations": [], "hypotheses": [], "gaps": []},
                "follow_ups": [f"Investigate “{o['title']}”" for o in c["options"]][:5]}
    if state.get("stopped"):
        return {"narrative": state["stopped"], "sections": {"facts": [], "interpretations": [], "hypotheses": [], "gaps": [state["stopped"]]}, "follow_ups": []}
    sig, pkg = state["signal"], state["package"]
    label, ask = sig["entity"]["label"], state["ask"]
    names = {e["id"]: e["name"] for e in state["entities"]}
    an, res = state.get("analysis") or {}, state.get("results") or {}
    facts, interp, hyps = [], [], []
    tw = pkg.get("time_window") or {}
    window = f"{tw.get('start')} to {tw.get('end')}" if tw.get("start") else f"{tw.get('lookback_days')} days to {tw.get('end')}"
    mode = ask["mode"]
    units = {m["key"]: m["unit"] for m in state.get("catalog") or []}

    if mode in ("profile", "compare"):
        by_member: dict[str, list[dict[str, Any]]] = {}
        for p in an.get("profile") or []:
            by_member.setdefault(p["member"], []).append(p)
        rank = lambda ps: -max([(p["percentile"] or 0) for p in ps if p["worse"]] or [0])
        ordered = sorted(by_member.items(), key=lambda kv: rank(kv[1]))
        shown = ordered if mode == "compare" else ordered[:MAX_MEMBERS]
        for mid, ps in shown:
            worst = sorted([p for p in ps if p["worse"] and p["percentile"] is not None], key=lambda p: -(p["percentile"] or 0))[:3]
            best = [p for p in ps if not p["worse"]][:2]
            if worst:
                facts.append(f"**{names.get(mid, mid)}**: " + "; ".join(
                    f"{p['label'].lower()} {_f(p['value'], p.get('unit'))} (median of {p['peers']} {cat.plural(label)}: {_f(p['peer_median'], p.get('unit'))}, "
                    f"worse than {p['percentile'] * 100:.0f}% of them)" for p in worst) + ".")
            if best:
                facts.append(f"{names.get(mid, mid)} is at or better than the median on " + ", ".join(p["label"].lower() for p in best) + ".")
        if len(ordered) > len(shown):
            rest = [names.get(m, m) for m, _ in ordered[len(shown):]]
            facts.append(f"{len(rest)} more {cat.plural(label)} were measured the same way, with smaller deviations: " + ", ".join(rest) + ".")
        if mode == "compare" and by_member:
            metrics = sorted({p["metric"] for p in an.get("profile") or []})
            for mk in metrics:
                ps = [p for p in an["profile"] if p["metric"] == mk]
                if len(ps) >= 2:
                    worst = max(ps, key=lambda p: p["percentile"] or 0)
                    interp.append(f"On {ps[0]['label'].lower()}, {names.get(worst['member'], worst['member'])} is the weaker of the {len(ps)} "
                                  f"({_f(worst['value'], worst.get('unit'))} against " + ", ".join(_f(p['value'], p.get('unit')) for p in ps if p is not worst) + ").")
    for tbl in res.get("tables") or []:
        if tbl["kind"] == "breakdown" and tbl["rows"]:
            dim = tbl["columns"][0]
            top = max(tbl["rows"], key=lambda r: r.get("share") or 0)
            if top.get("share") is not None:
                facts.append(f"By {dim.replace('_', ' ')}: {top[dim]} is {top['share'] * 100:.0f}% of the count for these {cat.plural(label)}, "
                             f"against {(top.get('population share') or 0) * 100:.0f}% across all {cat.plural(label)}.")
        if tbl["kind"] == "related":
            tl = cat.describe_key(rt["ontology"], tbl["target"])["label"]
            fl = [r for r in tbl["rows"] if r.get("flagged_in")]
            facts.append(f"{tbl['total']} {cat.plural(tl)} are linked to these {cat.plural(label)} in the data. Most affected: "
                         + ", ".join(r["name"] for r in tbl["rows"][:5]) + ".")
            if fl:
                facts.append(f"{len(fl)} of them are also flagged by another signal: " + ", ".join(f"{r['name']} ('{r['flagged_in']}')" for r in fl[:4]) + ".")
    for tr in res.get("trends") or []:
        for nm, series in tr["series"].items():
            pts = [(p, v) for p, v in zip(tr["periods"], series) if v is not None]
            if len(pts) >= 2:
                facts.append(f"{nm}: {tr['label'].lower()} went from {_f(pts[0][1], tr['unit'])} ({pts[0][0][:7]}) to {_f(pts[-1][1], tr['unit'])} ({pts[-1][0][:7]}).")
        base = [(p, v) for p, v in zip(tr["periods"], tr["baseline"]) if v is not None]
        if len(base) >= 2:
            facts.append(f"All {cat.plural(label)}: {_f(base[0][1], tr['unit'])} to {_f(base[-1][1], tr['unit'])} over the same months.")
    for ln in state.get("links") or []:
        if ln["kind"] == "associated_with":
            facts.append(ln["basis"]["statement"])
            if ln.get("strong"):
                interp.append("The two signals are associated in the data: the entities overlap and the measure differs there. "
                              "This does not show that one causes the other.")
            else:
                interp.append("No meaningful association was found between the two signals on this measure.")
        elif ln["kind"] == "overlaps":
            interp.append(ln["basis"]["statement"] + " The overlap is a link to explore, not a cause.")
    rec = res.get("records")
    if rec is not None:
        pg = rec.get("pagination") or {}
        facts.append(f"{pg.get('total', len(rec['rows']))} supporting records ({rec['source']}); the first {len(rec['rows'])} are shown below.")
    for c in state.get("children") or []:
        (hyps if c["classification"] == "hypothesis" else interp).append(c["summary"] + (" (new signal, linked to the original)" if c["classification"] != "hypothesis" else ""))
    for d in (an.get("deviations") or [])[:3]:
        if not any(names.get(d["member"], d["member"]) in c["title"] for c in state.get("children") or []):
            interp.append(f"{names.get(d['member'], d['member'])} stands out on {d['label'].lower()} ({d['ratio']:.1f}x the peer median).")
    if mode == "explain" or (state.get("branch") or {}).get("new"):
        st = pkg.get("statements") or {}
        if mode == "explain":
            det = pkg.get("detection") or {}
            facts = [f"Detected by {det.get('capability_id') or det.get('rule')}" + (f" ({det.get('capability_name')})" if det.get("capability_name") else "")
                     + f" on data from {', '.join((pkg.get('provenance') or {}).get('data_sources') or []) or 'the governed sources'}, window {window}."]
            if det.get("criteria"):
                facts.append(f"Criteria: {det['criteria']}")
            if det.get("methodology"):
                facts.append(f"Method: {det['methodology']}")
            facts += st.get("facts") or []
            interp += st.get("interpretations") or []
            v = pkg.get("versions") or {}
            facts.append("Versions: " + "; ".join(x for x in [
                f"capability {v['capability']['id']} v{v['capability'].get('version')}" if v.get("capability") else None,
                f"playbook {v['playbook'].get('key')} v{v['playbook'].get('version')}" if (v.get("playbook") or {}).get("key") else None,
                ("security context " + ", ".join(f"{x['key']} v{x['version']}" for x in v.get("security_context") or [])) if v.get("security_context") else None,
                f"ontology {v['ontology']}" if v.get("ontology") else None] if x) + ".")
            facts.append(f"{len(pkg.get('queries') or [])} governed queries produced the finding; each is listed under the evidence.")
        hyps += [h for h in st.get("hypotheses") or [] if h not in hyps][:3]
    gaps = (state.get("validation") or {}).get("gaps") or []
    rv = state.get("revalidation")

    head = f"**Investigating:** {sig['title']}"
    lines = [head, "", f"*{len(state['entities'])} {cat.plural(label) if len(state['entities']) != 1 else label} · window {window} · original analysis {(state.get('branch') or {}).get('root_investigation_id')}*"]
    if rv:
        lines += ["", f"**Evidence check:** {rv['status'].replace('_', ' ')}. {rv.get('detail') or ''}"]
    if facts:
        lines += ["", "**Observed in the data**", *[f"- {x}" for x in facts]]
    if interp:
        lines += ["", "**Interpretation**", *[f"- {x}" for x in interp]]
    if hyps:
        lines += ["", "**Hypotheses to validate** (not confirmed by the data)", *[f"- {x}" for x in hyps]]
    if gaps:
        lines += ["", "**Data gaps and limits**", *[f"- {x}" for x in gaps]]
    if not facts and not interp:
        lines += ["", "No measurable results for this question. See the data gaps above."]
    sections = {"facts": facts, "interpretations": interp, "hypotheses": hyps, "gaps": gaps}
    return {"narrative": "\n".join(lines), "sections": sections, "follow_ups": suggestions(state, rt)}
