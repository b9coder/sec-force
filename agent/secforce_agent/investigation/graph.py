"""The signal investigation graph: a targeted, evidence-backed follow-up on one signal (or a link between two).

  resolve_signal  -> load_evidence -> resolve_entities -> plan_investigation -> execute -> analyse -> validate
                  -> record_findings -> respond
  (a clarification question goes straight to respond)

It reuses the agent's governed machinery: the metric service (SQL, API or MCP sources, typed filters), the query
executor and its allowlist, agent policies (role, limits, Python), the secure sandbox for statistics, and the same
node wrapper, so every step is timed, streamed to the UI and recorded with the run.
"""
from __future__ import annotations

import re
import time
from typing import Annotated, Any, TypedDict
import operator

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from secforce_agent.agents.nodes.core import _rt, node
from secforce_agent.investigation import asks, catalog as cat, evidence, stats
from secforce_shared.models import Insight, InvestigationBranch, SignalLink
from secforce_shared.serialize import safe
from secforce_shared.studio import metric_service, policies
from secforce_shared.studio.metrics import MetricError


class DrillState(TypedDict, total=False):
    question: str
    context: dict[str, Any]
    resolution: dict[str, Any]
    conversation_id: str | None
    initiated_by: str
    signal: dict[str, Any]
    others: list[dict[str, Any]]
    branch: dict[str, Any]
    ask: dict[str, Any]
    catalog: list[dict[str, Any]]
    package: dict[str, Any]
    other_packages: list[dict[str, Any]]
    revalidation: dict[str, Any] | None
    policy: dict[str, Any]
    entities: list[dict[str, Any]]
    plan: list[dict[str, Any]]
    results: dict[str, Any]
    analysis: dict[str, Any]
    validation: dict[str, Any]
    children: list[dict[str, Any]]
    links: list[dict[str, Any]]
    narrative: str
    sections: dict[str, Any]
    follow_ups: list[str]
    clarify: dict[str, Any] | None
    stopped: str | None
    trace: Annotated[list[dict[str, Any]], operator.add]
    errors: Annotated[list[str], operator.add]
    queries: Annotated[list[dict[str, Any]], operator.add]


def _inv(config: RunnableConfig) -> str | None:
    return _rt(config).get("investigation_id")


def _fmt(v: Any, unit: str | None = None) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        if unit == "ratio":
            return f"{f * 100:.0f}%"
        s = f"{f:,.0f}" if abs(f) >= 100 or f == int(f) else f"{f:,.1f}"
        return s + (f" {unit}" if unit in ("days",) else "")
    return str(v)


# ----------------------------------------------------------------------------- 1. resolve the signal and the ask
@node("resolve_signal", "Identify the signal and what to investigate")
def resolve_signal(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db = rt["db"]
    res = state.get("resolution") or {}
    if res.get("clarify"):
        return {"clarify": {"text": res["clarify"], "options": [{"id": s["id"], "title": s["title"]} for s in res["options"]]},
                "_summary": f"The question fits {len(res['options'])} signals: asking which one.", "_status": "needs_input"}
    refs = res["signals"]
    sig = refs[-1] if len(refs) == 1 else _effect(state.get("question", ""), refs)
    others = [s for s in refs if s["id"] != sig["id"]]
    catalog = cat.metric_catalog(db, sig.get("domain"))
    ask = asks.interpret(db, state.get("question", ""), sig, refs, res.get("targets") or [], catalog, rt["ontology"])
    conv = state.get("conversation_id")
    br = None
    if conv:
        br = db.query(InvestigationBranch).filter(InvestigationBranch.conversation_id == conv, InvestigationBranch.signal_id == sig["id"]).one_or_none()
    root = db.get(Insight, sig["id"])
    if br is None:
        br = InvestigationBranch(conversation_id=conv, signal_id=sig["id"], root_investigation_id=(root.root_investigation_id or root.investigation_id) if root else sig["investigation_id"],
                                 title=sig["title"], entity_key=sig["entity"]["key"], entity_ids=sig["entity"]["ids"], created_by=state.get("initiated_by") or "user")
        db.add(br)
    br.turns = (br.turns or 0) + 1
    br.last_question = state.get("question", "")
    br.status = "open"
    db.flush()
    branch = {"id": br.id, "signal_id": sig["id"], "title": br.title, "turns": br.turns, "root_investigation_id": br.root_investigation_id, "new": br.turns == 1}
    db.commit()
    return {"signal": sig, "others": others, "ask": ask, "catalog": catalog, "branch": branch,
            "_summary": f"Signal: {sig['title']} ({len(sig['entity']['ids'])} {cat.plural(sig['entity']['label'])}; {res.get('reason')})"
                        + (f"; linked with: {', '.join(o['title'] for o in others)}" if others else "")
                        + f". Ask: {ask['mode']}" + (f", measures {', '.join(m['key'] for m in ask['measures'])}" if ask["measures"] else "")
                        + (f", related {', '.join(ask['targets'])}" if ask["targets"] else "") + (f", by {ask['breakdown']}" if ask["breakdown"] else "")
                        + (", trend" if ask["trend"] else ""),
            "_details": {"signal_id": sig["id"], "branch": branch, "reason": res.get("reason"), "mode": ask["mode"], "targets": ask["targets"],
                         "measures": [m["key"] for m in ask["measures"]], "terms": ask["terms"]}}


def _effect(question: str, refs: list[dict[str, Any]]) -> dict[str, Any]:
    """Of two referenced signals, the one named last is the effect ("are these servers contributing to the application delays")."""
    q = question.lower()
    pos = {}
    for s in refs:
        hits = [m.start() for n in s["entity"]["nouns"] for m in re.finditer(rf"\b{re.escape(n)}\b", q)]
        pos[s["id"]] = max(hits) if hits else -1
    return max(refs, key=lambda s: pos[s["id"]])


def route_after_resolve(state: DrillState) -> str:
    return "respond" if state.get("clarify") else "load_evidence"


# ----------------------------------------------------------------------------- 2. evidence, policy and freshness
@node("load_evidence", "Load the evidence package and apply policy")
def load_evidence(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, ex = rt["db"], rt["executor"]
    sig = state["signal"]
    role = ((state.get("context") or {}).get("role") or "analyst").lower()
    eff = policies.effective_policy(db, domains=[sig["domain"]] if sig.get("domain") else [], capability_ids=[sig["capability_id"]] if sig.get("capability_id") else [], role=role)
    deny = policies.check_role(eff, role)
    if deny:
        return {"stopped": f"Policy: {deny}", "policy": {"role": role, "denied": deny}, "_summary": f"Denied: {deny}", "_status": "stopped"}
    from secforce_agent.metadata import meta

    sens = {e.key: e.sensitivity for e in meta(db).ontology_entities()}
    max_s = policies.SENSITIVITY.index(eff.get("max_sensitivity", "restricted"))
    keys = {sig["entity"]["key"].split(".")[0], *(o["entity"]["key"].split(".")[0] for o in state.get("others") or []),
            *(t.split(".")[0] for t in state["ask"]["targets"])}
    too = sorted(k for k in keys if policies.SENSITIVITY.index(sens.get(k, "internal")) > max_s)
    if too:
        return {"stopped": f"Policy: {', '.join(too)} is classified above '{eff['max_sensitivity']}' for role '{role}'.", "policy": {"role": role},
                "_summary": f"Blocked by policy: {', '.join(too)}", "_status": "stopped"}
    ex.max_queries = min(ex.max_queries or 10**6, int(eff["max_queries"]))
    ex.max_rows = min(ex.max_rows or 10**9, int(eff["max_rows"]))
    ex.run_context = {"policy": eff, "investigation_id": _inv(config), "role": role, "started": time.time()}
    pkgs = []
    for s in [sig, *(state.get("others") or [])]:
        p = evidence.package_for(db, s["id"])
        if p is not None and (p.detection or {}).get("type", "capability") == "capability" and len(p.entities or []) < len(s["entity"]["ids"]):
            db.delete(p)  # recorded before the full entity set was kept: rebuild it from the stored signal
            db.flush()
            p = None
        if p is None:  # a signal from before evidence packages existed: build it from the stored signal now
            ins = db.get(Insight, s["id"])
            p = evidence.build_package(db, rt["ontology"], {**(ins.payload or {}), "id": ins.id, "capability_id": ins.capability_id, "domain": ins.domain},
                                       investigation_id=ins.investigation_id, catalog=state.get("catalog"))
            db.flush()
        pkgs.append(p)
    reval = None
    if state["branch"].get("new") or state["ask"].get("revalidate") or state["ask"]["mode"] == "explain":
        ins = db.get(Insight, sig["id"])
        reval = evidence.revalidate(db, rt, pkgs[0], ins)
    db.commit()
    python_on = bool((eff.get("python") or {}).get("enabled", True))
    return {"package": evidence.to_dict(pkgs[0]), "other_packages": [evidence.to_dict(p) for p in pkgs[1:]], "revalidation": reval,
            "policy": {"role": role, "max_queries": eff["max_queries"], "max_rows": eff["max_rows"], "python": python_on,
                       "sources": [x.get("key") for x in eff.get("sources") or []]},
            "_summary": f"Evidence package {pkgs[0].id}: {len(pkgs[0].entities or [])} entities, {len(pkgs[0].queries or [])} query references, window "
                        f"{(pkgs[0].time_window or {}).get('start')} to {(pkgs[0].time_window or {}).get('end')}"
                        + (f"; revalidation: {reval['status']}" if reval else "") + f"; policy for role '{role}' applied.",
            "_details": {"package": pkgs[0].id, "revalidation": reval, "versions": pkgs[0].versions}}


def route_after_evidence(state: DrillState) -> str:
    return "respond" if state.get("stopped") else "resolve_entities"


# ----------------------------------------------------------------------------- 3. entities
@node("resolve_entities", "Resolve the affected entities")
def resolve_entities(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    pkg = state["package"]
    ents = [{"id": str(e["id"]), "name": e.get("name") or str(e["id"]), "metrics": e.get("metrics") or {}} for e in pkg["entities"] if e.get("id") is not None]
    q = (state.get("question") or "").lower()
    named = [e for e in ents if len(e["name"]) >= 4 and re.search(rf"\b{re.escape(e['name'].lower())}\b", q)]
    focus = named if named and state["ask"]["mode"] != "relation" else ents
    return {"entities": focus,
            "_summary": f"{len(focus)} {cat.plural(state['signal']['entity']['label'])}: " + ", ".join(e["name"] for e in focus[:8])
                        + (f" (of {len(ents)} in the signal, as named in the question)" if focus is not ents else ""),
            "_details": {"entity_key": pkg["entity_key"], "entities": focus[:50]}}


# ----------------------------------------------------------------------------- 4. plan
@node("plan_investigation", "Plan the targeted investigation")
def plan_investigation(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    ask, sig = state["ask"], state["signal"]
    key, label = sig["entity"]["key"], sig["entity"]["label"]
    n = len(state["entities"])
    these = f"these {n} {cat.plural(label)}" if n != 1 else f"{state['entities'][0]['name']}"
    steps: list[dict[str, Any]] = []

    def add(kind: str, title: str, **kw):
        steps.append({"id": f"s{len(steps) + 1}", "kind": kind, "title": title, "status": "pending", **kw})

    mode = ask["mode"]
    if mode in ("profile", "compare"):
        trendable = [m for m in ask["measures"] if m["time_mode"] != "none" and (not m["outputs"] or "trend" in m["outputs"])]
        point = [m for m in ask["measures"] if m not in trendable]
        specific = ask["trend"] or ask["breakdown"]
        for m in ask["measures"] if not specific else (point if ask["trend"] else []):
            add("measure", f"{m['name']}: {these} against all {cat.plural(label)}", metric=m["key"])
        if ask["breakdown"]:
            for m in (ask["measures"] or [])[:2]:
                add("breakdown", f"{m['name']} of {these} by {ask['breakdown'].replace('_', ' ')}, against all {cat.plural(label)}", metric=m["key"], dimension=ask["breakdown"])
        if ask["trend"]:
            for m in trendable[:2]:
                add("trend", f"{m['name']} per month for {these}, with the overall trend as baseline", metric=m["key"])
            for m in point:
                add("gap", f"{m['name']} is measured at a point in time and has no monthly history; shown as of the signal's date instead")
    elif mode == "related":
        tkeys = cat.entity_keys(rt["ontology"], state["catalog"])
        for t in ask["targets"]:
            fit = [m for m in ask["measures"] if t in m["dims"] and key in m["params"]] or \
                  [m for m in state["catalog"] if t in m["dims"] and key in m["params"] and m["unit"] == "count"][:2]
            tl = tkeys.get(t, {}).get("label", t)
            if not fit:
                add("gap", f"No published metric links {cat.plural(label)} to {cat.plural(tl)}", target=t)
            for m in fit:
                add("related", f"{cat.plural(tl).capitalize()} linked to {these}: {m['name']} by {tl}", metric=m["key"], target=t)
    elif mode == "relation":
        other = state["others"][0]
        okey, olabel = other["entity"]["key"], other["entity"]["label"]
        fit = [m for m in state["catalog"] if key in m["params"] and okey in m["params"] and m["key"] in {x["key"] for x in ask["measures"]}] or \
              [m for m in state["catalog"] if key in m["params"] and okey in m["params"]][:3]
        if not fit:
            add("gap", f"No published metric can be filtered by both {label} and {olabel}")
        for m in fit:
            add("relation", f"{m['name']} of {these}: on the {len(other['entity']['ids'])} flagged {cat.plural(olabel)} vs elsewhere", metric=m["key"], other=other["id"])
    elif mode == "records":
        add("records", f"Fetch the supporting records of {these} (first page)")
    elif mode == "explain":
        add("explain", "Explain the detection: criteria, thresholds, data, queries and versions")
    if mode in ("profile", "compare", "related", "relation") and any(s["kind"] != "gap" for s in steps):
        add("python", "Compute peer deviation and concentration (secure Python sandbox)")
    add("validate", "Validate sample sizes, coverage and freshness")
    if mode in ("profile", "compare", "related", "relation"):
        add("signals", "Record new signals linked to the original signal")
    return {"plan": steps, "_summary": f"{len(steps)} step(s): " + "; ".join(s["title"] for s in steps),
            "_details": {"steps": steps, "mode": mode}}


# ----------------------------------------------------------------------------- 5. execute
def _window(pkg: dict[str, Any]) -> dict[str, Any]:
    tw = pkg.get("time_window") or {}
    return {"window_days": tw.get("lookback_days"), "as_of": tw.get("as_of") or tw.get("end")}


def _metric(state: DrillState, key: str) -> dict[str, Any]:
    return next(m for m in state["catalog"] if m["key"] == key)


@node("execute", "Run the investigation steps")
def execute(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, ex, onto = rt["db"], rt["executor"], rt["ontology"]
    sig, pkg = state["signal"], state["package"]
    key = sig["entity"]["key"]
    ids = [e["id"] for e in state["entities"]]
    names = {e["id"]: e["name"] for e in state["entities"]}
    win = _window(pkg)
    results: dict[str, Any] = {"measures": [], "shares": [], "tables": [], "trends": [], "relation": [], "records": None, "related": {}}
    plan = [dict(s) for s in state["plan"]]
    flagged = _flagged_members(state)
    for st in plan:
        if st["kind"] in ("python", "validate", "signals"):
            continue
        t0 = time.perf_counter()
        q0 = len(ex.log)
        try:
            if st["kind"] == "measure":
                m = _metric(state, st["metric"])
                r = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "breakdown", "dimension": m["dims"][key], **win},
                                            purpose=f"Investigate signal: {m['name']} per {sig['entity']['label']}")
                for row in r["rows"]:
                    results["measures"].append({"metric": m["key"], "label": m["name"], "member": str(row["dimension"]), "value": row.get("value"),
                                                "n": row.get("sample_size") or 0, "in_set": str(row["dimension"]) in names,
                                                "higher_is_better": m["higher_is_better"], "unit": m["unit"]})
                st["rows"] = len(r["rows"])
                st["detail"] = f"{sum(1 for x in r['rows'] if str(x['dimension']) in names)} of {len(ids)} {cat.plural(sig['entity']['label'])} have data; {len(r['rows'])} in the population"
            elif st["kind"] == "breakdown":
                m = _metric(state, st["metric"])
                dim = st["dimension"]
                mine = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "breakdown", "dimension": dim, **win,
                                                        "filters": [{"field": m["params"][key], "op": "in", "value": ids}]}, purpose=f"Investigate signal: {m['name']} by {dim} (signal entities)")
                pop = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "breakdown", "dimension": dim, **win}, purpose=f"Investigate signal: {m['name']} by {dim} (all)")
                tot_m = sum(float(x.get("value") or 0) for x in mine["rows"]) or 1.0
                tot_p = sum(float(x.get("value") or 0) for x in pop["rows"]) or 1.0
                popv = {str(x["dimension"]): x.get("value") for x in pop["rows"]}
                rows = [{dim: x["dimension"], m["name"]: x.get("value"), "share": round(float(x.get("value") or 0) / tot_m, 3) if m["unit"] == "count" else None,
                         "all " + cat.plural(sig["entity"]["label"]): popv.get(str(x["dimension"])),
                         "population share": round(float(popv.get(str(x["dimension"])) or 0) / tot_p, 3) if m["unit"] == "count" else None} for x in mine["rows"]]
                results["tables"].append({"title": st["title"], "columns": list(rows[0].keys()) if rows else [dim], "rows": rows, "kind": "breakdown", "step": st["id"]})
                for x in mine["rows"]:
                    results["shares"].append({"group": f"{m['key']} by {dim}", "metric": m["key"], "label": m["name"], "dimension": dim, "member": str(x["dimension"]),
                                              "member_name": str(x["dimension"]), "value": x.get("value") or 0, "n": x.get("sample_size") or 0, "unit": m["unit"], "flagged": False})
                st["rows"] = len(rows)
            elif st["kind"] == "trend":
                m = _metric(state, st["metric"])
                mine = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "trend", "period": "month", "dimension": m["dims"][key], **win,
                                                        "filters": [{"field": m["params"][key], "op": "in", "value": ids}]}, purpose=f"Investigate signal: {m['name']} trend per {sig['entity']['label']}")
                pop = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "trend", "period": "month", **win}, purpose=f"Investigate signal: {m['name']} trend (all)")
                periods = sorted({str(x["period"])[:10] for x in mine["rows"]} | {str(x["period"])[:10] for x in pop["rows"]})
                by = {(str(x["dimension"]), str(x["period"])[:10]): x.get("value") for x in mine["rows"]}
                popd = {str(x["period"])[:10]: x.get("value") for x in pop["rows"]}
                rows = [{"period": p, **{names.get(i, i): by.get((i, p)) for i in ids}, "all " + cat.plural(sig["entity"]["label"]): popd.get(p)} for p in periods]
                results["tables"].append({"title": st["title"], "columns": ["period", *[names.get(i, i) for i in ids], "all " + cat.plural(sig["entity"]["label"])],
                                          "rows": rows, "kind": "trend", "step": st["id"], "unit": m["unit"]})
                results["trends"].append({"metric": m["key"], "label": m["name"], "unit": m["unit"], "higher_is_better": m["higher_is_better"],
                                          "series": {names.get(i, i): [by.get((i, p)) for p in periods] for i in ids}, "baseline": [popd.get(p) for p in periods], "periods": periods})
                st["rows"] = len(rows)
            elif st["kind"] == "related":
                m = _metric(state, st["metric"])
                t = st["target"]
                r = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "breakdown", "dimension": m["dims"][t], **win,
                                                     "filters": [{"field": m["params"][key], "op": "in", "value": ids}]},
                                            purpose=f"Investigate signal: {t} linked to the signal's {cat.plural(sig['entity']['label'])} ({m['name']})")
                rows = sorted(r["rows"], key=lambda x: -(float(x.get("value") or 0)))
                tn = cat.names_for(onto, ex, t, [str(x["dimension"]) for x in rows[:40]])
                fl = flagged.get(t, {})
                rel = results["related"].setdefault(t, {})
                for x in rows:
                    mid = str(x["dimension"])
                    e = rel.setdefault(mid, {"id": mid, "name": tn.get(mid, mid), "flagged_in": fl.get(mid)})
                    e[m["name"]] = x.get("value")
                    results["shares"].append({"group": f"{m['key']} by {t}", "metric": m["key"], "label": m["name"], "dimension": t, "member": mid,
                                              "member_name": tn.get(mid, mid), "value": x.get("value") or 0, "n": x.get("sample_size") or 0, "unit": m["unit"],
                                              "flagged": bool(fl.get(mid))})
                st["rows"] = len(rows)
                st["detail"] = f"{len(rows)} linked; {sum(1 for x in rows if str(x['dimension']) in fl)} also flagged by another signal"
            elif st["kind"] == "relation":
                m = _metric(state, st["metric"])
                other = next(o for o in state["others"] if o["id"] == st["other"])
                okey, oids = other["entity"]["key"], other["entity"]["ids"]
                base = [{"field": m["params"][key], "op": "in", "value": ids}]
                vals = {}
                for part, extra in (("on", [{"field": m["params"][okey], "op": "in", "value": oids}]),
                                    ("elsewhere", [{"field": m["params"][okey], "op": "not_in", "value": oids}]), ("all", [])):
                    r = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "value", **win, "filters": base + extra},
                                                purpose=f"Investigate link: {m['name']} of the signal's {cat.plural(sig['entity']['label'])} ({part} the other signal's {cat.plural(other['entity']['label'])})")
                    vals[part] = {"value": r.get("value"), "n": r.get("sample_size")}
                members = metric_service.retrieve(db, ex, {"metric": m["key"], "output": "breakdown", "dimension": m["dims"][key], **win,
                                                           "filters": base + [{"field": m["params"][okey], "op": "in", "value": oids}]},
                                                  purpose="Investigate link: which signal entities have records on the other signal's entities") if key in m["dims"] else {"rows": []}
                results["relation"].append({"metric": m["key"], "label": m["name"], "unit": m["unit"], "higher_is_better": m["higher_is_better"], **vals,
                                            "other": other["id"], "other_label": other["entity"]["label"], "other_count": len(oids),
                                            "members_linked": [names.get(str(x["dimension"]), str(x["dimension"])) for x in members["rows"]]})
                st["rows"] = 3
            elif st["kind"] == "records":
                from secforce_shared.models import SignalEvidence

                p = db.get(SignalEvidence, pkg["id"])
                rec = evidence.records(db, ex, p, ids=ids, page=1, page_size=25)
                results["records"] = rec
                st["rows"] = len(rec["rows"])
                st["detail"] = f"{(rec.get('pagination') or {}).get('total')} records in total from {rec['source']}"
            elif st["kind"] == "explain":
                st["detail"] = "From the evidence package and the revalidation"
            elif st["kind"] == "gap":
                st["status"] = "skipped"
                continue
            st["status"] = "completed"
        except MetricError as e:
            st["status"], st["error"] = "failed", str(e)
        except Exception as e:  # keep the other steps going; the failure is reported with the answer
            st["status"], st["error"] = "failed", f"{type(e).__name__}: {str(e)[:200]}"
        st["duration_ms"] = int((time.perf_counter() - t0) * 1000)
        st["queries"] = len(ex.log) - q0
    for t, members in results["related"].items():
        rows = sorted(members.values(), key=lambda r: -max([float(v) for k, v in r.items() if k not in ("id", "name", "flagged_in") and isinstance(v, (int, float))] or [0]))
        results["tables"].append({"title": f"{cat.plural(cat.describe_key(onto, t)['label']).capitalize()} linked to the signal's {cat.plural(sig['entity']['label'])}",
                                  "columns": ["name", "id", *[c for c in rows[0].keys() if c not in ("id", "name", "flagged_in")], "flagged_in"] if rows else ["name"],
                                  "rows": rows[:50], "kind": "related", "target": t, "total": len(rows)})
    done = sum(1 for s in plan if s["status"] == "completed")
    failed = [s for s in plan if s["status"] == "failed"]
    return {"plan": plan, "results": safe(results), "errors": [f"{s['title']}: {s['error']}" for s in failed],
            "_summary": f"{done} step(s) completed" + (f", {len(failed)} failed" if failed else "") + f"; {len(results['measures'])} measured values.",
            "_details": {"steps": [{k: s.get(k) for k in ("id", "title", "status", "rows", "detail", "error", "queries")} for s in plan]}}


def _flagged_members(state: DrillState) -> dict[str, dict[str, str]]:
    """For each entity key, the members other signals in this conversation flagged (member id -> signal title)."""
    out: dict[str, dict[str, str]] = {}
    for s in (state.get("resolution") or {}).get("candidates") or []:
        if s["id"] == state["signal"]["id"] or s["classification"] == "hypothesis":
            continue
        for i in s["entity"]["ids"]:
            out.setdefault(s["entity"]["key"], {}).setdefault(str(i), s["title"])
    return out


# ----------------------------------------------------------------------------- 6. statistics in the sandbox
@node("analyse", "Compute deviations and concentrations (secure Python)")
def analyse(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    res = state.get("results") or {}
    if not res.get("measures") and not res.get("shares"):
        return {"analysis": {"profile": [], "deviations": [], "concentrations": []}, "_summary": "Nothing to compute for this ask.", "_status": "skipped"}
    out = stats.run(rt, res.get("measures") or [], res.get("shares") or [], (rt.get("agent_cfg") or {}).get("signal_investigation") or {},
                    python_enabled=state.get("policy", {}).get("python", True), investigation_id=_inv(config))
    plan = [dict(s, status="completed" if s["kind"] == "python" and out.get("sandbox", {}).get("status") in ("ok", "disabled by policy") else
                 ("failed" if s["kind"] == "python" else s["status"]), **({"sandbox": out.get("sandbox")} if s["kind"] == "python" else {})) for s in state["plan"]]
    return {"analysis": safe(out), "plan": plan,
            "_summary": f"{len(out.get('profile') or [])} peer comparison(s), {len(out.get('deviations') or [])} deviation(s), "
                        f"{len(out.get('concentrations') or [])} concentration(s); Python: {out.get('sandbox', {}).get('status')}",
            "_details": {"sandbox": out.get("sandbox"), "deviations": (out.get("deviations") or [])[:10], "concentrations": (out.get("concentrations") or [])[:10]}}


# ----------------------------------------------------------------------------- 7. validation
@node("validate", "Validate the results")
def validate(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    res, sig = state.get("results") or {}, state["signal"]
    ids = {e["id"] for e in state["entities"]}
    checks, gaps = [], []
    for m in {x["metric"] for x in res.get("measures") or []}:
        have = {x["member"] for x in res["measures"] if x["metric"] == m and x["in_set"]}
        missing = ids - have
        label = next(x["label"] for x in res["measures"] if x["metric"] == m)
        checks.append({"check": f"{label}: coverage of the signal's entities", "ok": not missing,
                       "detail": f"{len(have)} of {len(ids)} have data" + (f"; no data for {', '.join(sorted(missing)[:5])}" if missing else "")})
        if missing:
            gaps.append(f"{label}: no data for {len(missing)} of the {len(ids)} {cat.plural(sig['entity']['label'])} in the window.")
    small = [p for p in (state.get("analysis") or {}).get("profile") or [] if p["n"] < stats.DEFAULTS["min_n"]]
    if small:
        checks.append({"check": "Sample sizes", "ok": False, "detail": f"{len(small)} value(s) rest on fewer than {stats.DEFAULTS['min_n']} records"})
        gaps.append(f"{len(small)} measured value(s) rest on fewer than {stats.DEFAULTS['min_n']} records; read them with care.")
    for s in state.get("plan") or []:
        if s["status"] == "failed":
            gaps.append(f"{s['title']}: {s.get('error')}")
        if s["kind"] == "gap":
            gaps.append(s["title"] + ".")
    rv = state.get("revalidation")
    if rv:
        checks.append({"check": "Original finding reproduced", "ok": rv["status"] == "reproduced", "detail": rv.get("detail")})
        if rv["status"] in ("changed", "not_reproduced", "unavailable"):
            gaps.append(f"Revalidation: {rv['detail']}")
        if rv.get("freshness"):
            gaps.append(rv["freshness"])
    pkg_gaps = ((state.get("package") or {}).get("statements") or {}).get("gaps") or []
    gaps = list(dict.fromkeys(pkg_gaps + gaps))
    if (state.get("package") or {}).get("completeness", 1) < 0.8:
        gaps.append(f"The original evidence was {state['package']['completeness'] * 100:.0f}% complete.")
    plan = [dict(s, status="completed") if s["kind"] == "validate" else s for s in state["plan"]]
    ok = all(c["ok"] for c in checks)
    return {"validation": {"ok": ok, "checks": checks, "gaps": gaps}, "plan": plan,
            "_summary": f"{sum(c['ok'] for c in checks)}/{len(checks)} check(s) passed" + (f"; {len(gaps)} data gap(s) noted" if gaps else ""),
            "_details": {"checks": checks, "gaps": gaps}}


# ----------------------------------------------------------------------------- 8. child signals and links
@node("record_findings", "Record new signals and links")
def record_findings(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    rt = _rt(config)
    db, onto = rt["db"], rt["ontology"]
    if not any(s["kind"] == "signals" for s in state.get("plan") or []):
        return {"children": [], "links": [], "_summary": "Not needed for this ask.", "_status": "skipped"}
    sig, pkg = state["signal"], state["package"]
    inv_id = _inv(config)
    parent = db.get(Insight, sig["id"])
    root_inv = parent.root_investigation_id or parent.investigation_id
    an, res = state.get("analysis") or {}, state.get("results") or {}
    label = sig["entity"]["label"]
    names = {e["id"]: e["name"] for e in state["entities"]}
    win = _window(pkg)
    existing = {i.title for i in db.query(Insight).filter(Insight.parent_id == sig["id"])}
    queries = [q for q in rt["executor"].log if q.get("status") == "ok"]
    candidates: list[dict[str, Any]] = []
    for d in (an.get("deviations") or [])[:3]:
        m = _metric(state, d["metric"])
        nm = names.get(d["member"], d["member"])
        candidates.append({
            "title": f"{nm}: {d['label'].lower()} {_fmt(d['value'], m['unit'])}, {d['ratio']:.1f}x the median of other {cat.plural(label)}",
            "summary": f"{nm} is worse than {d['percentile'] * 100:.0f}% of {d['peers']} {cat.plural(label)} on {d['label'].lower()} "
                       f"({_fmt(d['value'], m['unit'])} against a median of {_fmt(d['peer_median'], m['unit'])}, {d['n']} records).",
            "classification": "confirmed", "severity": "high" if d["ratio"] >= 3 else "medium", "confidence": round(min(0.9, 0.55 + 0.05 * d["ratio"]), 2),
            "entity_key": sig["entity"]["key"], "entity_type": sig["entity"]["key"].split(".")[0], "entities": [{"id": d["member"], "name": nm, "metrics": {d["label"]: d["value"]}}],
            "metrics": [{"label": d["label"], "value": d["value"], "format": m.get("format"), "baseline": d["peer_median"], "baseline_label": f"Median of other {cat.plural(label)}"}],
            "criteria": f"Worse than {stats.DEFAULTS['percentile'] * 100:.0f}% of peers and at least {stats.DEFAULTS['ratio']}x their median, on at least {stats.DEFAULTS['min_n']} records.",
            "rule": "peer_deviation", "relationship": f"Found while investigating '{sig['title']}': a measure where this {label} stands out from its peers.",
            "checks": [{"label": d["label"], "member": d["member"], "value": d["value"],
                        "request": {"metric": m["key"], "output": "breakdown", "dimension": m["dims"][sig["entity"]["key"]], **win}}]})
    for c in (an.get("concentrations") or [])[:2]:
        m = _metric(state, c["metric"])
        dim_key = c["dimension"]
        dim_label = cat.describe_key(onto, dim_key)["label"] if dim_key in cat.entity_keys(onto, state["catalog"]) else dim_key.replace("_", " ")
        ek = dim_key if dim_key in cat.entity_keys(onto, state["catalog"]) else ""
        req_dim = m["dims"].get(dim_key) or dim_key
        candidates.append({
            "title": f"{c['share'] * 100:.0f}% of the {c['label'].lower()} of these {cat.plural(label)} is in {dim_label} {c['member_name']}",
            "summary": f"{_fmt(c['value'])} of {_fmt(c['total'])} ({c['share'] * 100:.0f}%) of the {c['label'].lower()} of the signal's {len(names)} {cat.plural(label)} "
                       f"falls on {dim_label} {c['member_name']}, across {c['members']} {cat.plural(dim_label)}."
                       + (f" It is also flagged by another signal." if c.get("flagged") else ""),
            "classification": "confirmed", "severity": "medium", "confidence": 0.7, "entity_key": ek or f"attribute.{dim_key}",
            "entity_type": (ek or dim_key).split(".")[0], "entities": [{"id": c["member"], "name": c["member_name"], "metrics": {c["label"]: c["value"], "Share": c["share"]}}],
            "metrics": [{"label": f"Share of {c['label'].lower()}", "value": c["share"], "format": "pct", "baseline": round(1 / c["members"], 3), "baseline_label": "Even split"}],
            "criteria": f"One {dim_label} holds at least {stats.DEFAULTS['share'] * 100:.0f}% of the count, with at least {stats.DEFAULTS['min_n']} records.",
            "rule": "concentration", "relationship": f"Found while investigating '{sig['title']}': the problem concentrates in one {dim_label}.",
            "checks": [{"label": c["label"], "member": c["member"], "value": c["value"],
                        "request": {"metric": m["key"], "output": "breakdown", "dimension": req_dim, **win,
                                    "filters": [{"field": m["params"][sig["entity"]["key"]], "op": "in", "value": list(names)}]}}]})
    links: list[dict[str, Any]] = []
    for r in res.get("relation") or []:
        on, al = r["on"], r["all"]
        if on.get("value") is None or al.get("value") is None:
            continue
        other = next(o for o in state["others"] if o["id"] == r["other"])
        if r["unit"] == "count":
            share = float(on["value"]) / float(al["value"]) if al["value"] else 0
            strong = share >= 0.3 and float(on["value"]) >= stats.DEFAULTS["min_n"]
            basis = {"metric": r["metric"], "share": round(share, 3), "on": on, "all": al, "members_linked": r["members_linked"]}
            text = f"{share * 100:.0f}% of the {r['label'].lower()} of these {cat.plural(label)} sits on the {r['other_count']} {cat.plural(r['other_label'])} of the other signal."
        else:
            el = r["elsewhere"]
            if el.get("value") in (None, 0) or on.get("value") is None:
                continue
            ratio = float(on["value"]) / float(el["value"])
            worse = ratio < 1 if r["higher_is_better"] else ratio > 1
            strong = worse and (ratio >= 1.25 or ratio <= 0.8) and (on.get("n") or 0) >= stats.DEFAULTS["min_n"]
            basis = {"metric": r["metric"], "ratio": round(ratio, 3), "on": on, "elsewhere": el, "members_linked": r["members_linked"]}
            text = (f"{r['label']} on those {cat.plural(r['other_label'])}: {_fmt(on['value'], r['unit'])} against {_fmt(el['value'], r['unit'])} elsewhere "
                    f"({on.get('n')} and {el.get('n')} records).")
        links.append({"from": sig["id"], "to": other["id"], "kind": "associated_with", "basis": {**basis, "statement": text, "causal": False}, "strong": strong})
        if strong:
            candidates.append({
                "title": f"The flagged {cat.plural(r['other_label'])} are associated with the {r['label'].lower()} of these {cat.plural(label)}",
                "summary": text + " This is an association in the data, not proof that one causes the other.",
                "classification": "hypothesis", "severity": "low", "confidence": 0.5, "entity_key": sig["entity"]["key"], "entity_type": sig["entity"]["key"].split(".")[0],
                "entities": [{"id": i, "name": n, "metrics": {}} for i, n in names.items() if n in r["members_linked"]] or [{"id": i, "name": n, "metrics": {}} for i, n in names.items()],
                "metrics": [{"label": r["label"] + " (on flagged)", "value": on["value"], "format": "pct" if r["unit"] == "ratio" else None,
                             "baseline": (r.get("elsewhere") or {}).get("value") if r["unit"] != "count" else al["value"],
                             "baseline_label": "Elsewhere" if r["unit"] != "count" else "All"}],
                "criteria": "At least 30% of the count on the other signal's entities, or a rate at least 25% worse there, on enough records.",
                "rule": "association", "relationship": f"Links '{sig['title']}' and '{other['title']}'. Correlation only: not evidence of causation.",
                "link_to": other["id"], "checks": []})
    for t, members in (res.get("related") or {}).items():
        over = [m for m in members.values() if m.get("flagged_in")]
        if over:
            to = next((s for s in (state.get("resolution") or {}).get("candidates") or [] if s["title"] == over[0]["flagged_in"]), None)
            if to is not None:
                links.append({"from": sig["id"], "to": to["id"], "kind": "overlaps", "strong": True,
                              "basis": {"entity_key": t, "members": [m["name"] for m in over][:20], "count": len(over), "causal": False,
                                        "statement": f"{len(over)} of the {cat.plural(cat.describe_key(onto, t)['label'])} linked to these {cat.plural(label)} are also flagged by '{to['title']}'."}})
    children = []
    for c in candidates:
        if c["title"] in existing:
            continue
        payload = {"title": c["title"], "summary": c["summary"], "severity": c["severity"], "classification": c["classification"], "confidence": c["confidence"],
                   "domain": sig.get("domain"), "domain_name": (parent.payload or {}).get("domain_name"), "entity_type": c["entity_type"], "entity_key": c["entity_key"],
                   "affected_entities": [{**e, "type": c["entity_type"]} for e in c["entities"]], "affected_count": len(c["entities"]), "metrics": c["metrics"],
                   "detection_criteria": c["criteria"], "methodology": f"Signal investigation ({c['rule'].replace('_', ' ')}) over governed metric results.",
                   "time_period": (parent.payload or {}).get("time_period"), "data_sources": sorted({t for q in queries for t in q.get("tables") or []}),
                   "how_discovered": f"Found while investigating '{sig['title']}' ({state.get('question')}).", "sql": [{k: q.get(k) for k in ("purpose", "sql", "rows", "duration_ms", "params")} for q in queries][-8:],
                   "evidence": {"columns": list(c["entities"][0].keys()) if c["entities"] else [], "rows": c["entities"], "row_count": len(c["entities"]), "calculations": [c["criteria"]]},
                   "parent_signal": {"id": sig["id"], "title": sig["title"]}, "relationship": c["relationship"], "hypotheses": [], "priority": 40 if c["classification"] == "hypothesis" else 50,
                   "scores": {"confidence": c["confidence"], "data_completeness": float(pkg.get("completeness") or 1.0)}, "capability_name": "Signal investigation"}
        row = Insight(investigation_id=inv_id, capability_id=None, domain=sig.get("domain") or "unknown", title=c["title"][:2000], summary=c["summary"], severity=c["severity"],
                      confidence=c["confidence"], classification=c["classification"], priority_score=payload["priority"], payload=safe(payload),
                      parent_id=sig["id"], branch_id=state["branch"]["id"], root_investigation_id=root_inv)
        db.add(row)
        db.flush()
        evidence.build_package(db, onto, {**payload, "id": row.id}, investigation_id=inv_id, catalog=state["catalog"], queries=payload["sql"],
                               detection={"type": "investigation", "rule": c["rule"], "criteria": c["criteria"], "parent_signal_id": sig["id"], "branch_id": state["branch"]["id"],
                                          "relationship": c["relationship"], "question": state.get("question")},
                               revalidation_spec={"checks": c["checks"]} if c["checks"] else None)
        db.add(SignalLink(from_signal_id=row.id, to_signal_id=sig["id"], kind="child_of", basis=safe({"relationship": c["relationship"], "rule": c["rule"]}), investigation_id=inv_id))
        if c.get("link_to"):
            db.add(SignalLink(from_signal_id=row.id, to_signal_id=c["link_to"], kind="associated_with", basis=safe({"relationship": c["relationship"], "causal": False}), investigation_id=inv_id))
        children.append({**payload, "id": row.id, "investigation_id": inv_id})
    for ln in links:
        if not db.query(SignalLink).filter(SignalLink.from_signal_id == ln["from"], SignalLink.to_signal_id == ln["to"], SignalLink.kind == ln["kind"]).first():
            db.add(SignalLink(from_signal_id=ln["from"], to_signal_id=ln["to"], kind=ln["kind"], basis=safe(ln["basis"]), investigation_id=inv_id))
    db.commit()
    plan = [dict(s, status="completed", detail=f"{len(children)} new signal(s), {len(links)} link(s)") if s["kind"] == "signals" else s for s in state["plan"]]
    return {"children": children, "links": safe(links), "plan": plan,
            "_summary": f"{len(children)} new signal(s) linked to '{sig['title']}'" + (f"; {len(links)} link(s) between signals" if links else ""),
            "_details": {"children": [{"id": c["id"], "title": c["title"], "classification": c["classification"]} for c in children], "links": links}}


# ----------------------------------------------------------------------------- 9. respond
@node("respond", "Return the evidence-backed findings")
def respond(state: DrillState, config: RunnableConfig) -> dict[str, Any]:
    from secforce_agent.investigation import narrative

    out = narrative.compose(state, _rt(config))
    return {**out, "_summary": f"{len(out['sections'].get('facts') or [])} observed fact(s), {len(out['sections'].get('hypotheses') or [])} hypothesis(es)"}


def build_graph():
    g = StateGraph(DrillState)
    for name, fn in (("resolve_signal", resolve_signal), ("load_evidence", load_evidence), ("resolve_entities", resolve_entities),
                     ("plan_investigation", plan_investigation), ("execute", execute), ("analyse", analyse), ("validate", validate),
                     ("record_findings", record_findings), ("respond", respond)):
        g.add_node(name, fn)
    g.add_edge(START, "resolve_signal")
    g.add_conditional_edges("resolve_signal", route_after_resolve, {"respond": "respond", "load_evidence": "load_evidence"})
    g.add_conditional_edges("load_evidence", route_after_evidence, {"respond": "respond", "resolve_entities": "resolve_entities"})
    for a, b in (("resolve_entities", "plan_investigation"), ("plan_investigation", "execute"), ("execute", "analyse"), ("analyse", "validate"),
                 ("validate", "record_findings"), ("record_findings", "respond")):
        g.add_edge(a, b)
    g.add_edge("respond", END)
    return g


_compiled = None


def compiled():
    global _compiled
    if _compiled is None:
        _compiled = build_graph().compile()
    return _compiled


NODE_TITLES = {"resolve_signal": "Identify the signal and what to investigate", "load_evidence": "Load the evidence package and apply policy",
               "resolve_entities": "Resolve the affected entities", "plan_investigation": "Plan the targeted investigation", "execute": "Run the investigation steps",
               "analyse": "Compute deviations and concentrations (secure Python)", "validate": "Validate the results", "record_findings": "Record new signals and links",
               "respond": "Return the evidence-backed findings"}
