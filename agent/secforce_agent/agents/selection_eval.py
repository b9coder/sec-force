"""Capability-selection evaluation: does each evaluation case's question pick the capabilities the SME expects?

Runs only the selection part of the investigation graph (understand → … → select and refine capabilities → policies), so
a few dozen questions take seconds, with the language model off (keyword rules), on (the configured provider) or both.
The cases are the published `eval_case` artifacts whose `expected` names capabilities (see
secforce_shared/evaluation/selection.py); the full evaluation in the Studio runs the same cases end to end.

    python -m secforce_agent.agents.selection_eval --llm both          # in the agent container
"""
from __future__ import annotations

import argparse
import time
import uuid
from typing import Any

from sqlalchemy.orm import Session

from secforce_shared.evaluation.selection import check_selection, is_selection_case
from secforce_shared.studio import registry


def selection_cases(db: Session, keys: list[str] | None = None) -> list[dict[str, Any]]:
    out = []
    for a in registry.published_all(db, "eval_case"):
        spec = a.spec or {}
        if (keys and a.key not in keys) or not is_selection_case(spec.get("expected") or {}) or spec.get("mode", "interactive") != "interactive":
            continue
        out.append({"key": a.key, "name": a.name, "question": spec["question"], "expected": spec.get("expected") or {}, "domains": spec.get("domains")})
    return out


def select(db: Session, question: str, *, llm: str = "configured", domains: list[str] | None = None) -> dict[str, Any]:
    """The capabilities a question selects, with the model's picks, without running any capability."""
    from secforce_agent.agents.graphs.investigation import selection_graph
    from secforce_agent.agents.llm import LLMClient
    from secforce_agent.agents.runner import _runtime

    rt = _runtime(db, None)
    if llm == "off":
        rt["llm"] = LLMClient({**rt["llm_cfg"], "provider": "mock"})
    state = {"mode": "interactive", "question": question, "requested_domains": domains or [], "requested_capabilities": [],
             "lookback_days": None, "scope_ids": None, "context": {"evaluation": "selection"}, "trace": [], "errors": [], "queries": []}
    config = {"configurable": {"thread_id": f"select-{uuid.uuid4().hex[:10]}", "runtime": rt}, "recursion_limit": 40}
    t0 = time.perf_counter()
    final = selection_graph().invoke(state, config)
    db.rollback()  # selection writes nothing that should stay (plans are created later, by plan_analysis)
    und = final.get("understanding") or {}
    return {"capabilities": [{"id": c["id"], "complementary": bool(c.get("complementary")), "why": c.get("selection_reason")}
                             for c in final.get("capabilities") or []],
            "picks": und.get("capability_picks") or [], "picked_by": und.get("picked_by"), "catalog_fit": und.get("catalog_fit"), "missing": und.get("missing_capability") or None,
            "category": (final.get("request_class") or {}).get("category"), "records": bool(final.get("data_request")),
            "explore": bool(final.get("explore")), "provider": rt["llm"].provider, "ms": int((time.perf_counter() - t0) * 1000)}


def evaluate(db: Session, *, llm: str = "configured", keys: list[str] | None = None) -> dict[str, Any]:
    """Score every selection case once. A `needs_llm` case only counts against the score when a live model is used."""
    results = []
    provider = None
    for case in selection_cases(db, keys):
        try:
            sel = select(db, case["question"], llm=llm, domains=case.get("domains"))
            checks, error = check_selection(case["expected"], sel["capabilities"]), None
        except Exception as e:  # one broken case must not hide the others
            db.rollback()
            sel, checks, error = {}, [], f"{type(e).__name__}: {str(e)[:200]}"
        provider = sel.get("provider") or provider
        passed = bool(checks) and all(c["passed"] for c in checks) and not error
        scored = not (case["expected"].get("needs_llm") and provider == "mock")
        results.append({**case, "passed": passed, "scored": scored, "checks": checks, "selection": sel, "error": error})
    scored = [r for r in results if r["scored"]]
    failed_calls = sum(1 for r in results if "failed" in str((r["selection"] or {}).get("picked_by") or ""))
    return {"llm": llm, "provider": provider, "cases": len(results), "scored": len(scored), "passed": sum(r["passed"] for r in scored),
            "model_failures": failed_calls, "results": results}


def report(ev: dict[str, Any]) -> str:
    lines = [f"LLM {ev['llm']} ({ev['provider']}): {ev['passed']}/{ev['scored']} passed"
             + (f", {ev['cases'] - ev['scored']} model-only case(s) not scored" if ev["cases"] != ev["scored"] else "")]
    if ev.get("model_failures"):
        why = next((r["selection"]["picked_by"] for r in ev["results"] if "failed" in str(r["selection"].get("picked_by") or "")), "")
        lines.append(f"  WARNING: the language model failed on {ev['model_failures']} question(s), so keyword rules picked instead: {why}")
    for r in ev["results"]:
        mark = "ok  " if r["passed"] else ("--  " if not r["scored"] else "FAIL")
        sel = r["selection"]
        got = ", ".join(c["id"] + ("*" if c["complementary"] else "") for c in sel.get("capabilities") or []) or "none"
        extra = f"  [fit {sel.get('catalog_fit')}{'; needs ' + sel['missing'] if sel.get('missing') else ''}]" if sel.get("catalog_fit") not in (None, "fits") else ""
        lines.append(f"  {mark} {r['key']}: {got}{extra}" + (f"  ERROR {r['error']}" if r["error"] else ""))
        if not r["passed"] and r["scored"]:
            for c in r["checks"]:
                if not c["passed"]:
                    lines.append(f"         {c['check']}: expected {c['expected']}, got {c['actual']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--llm", choices=["off", "configured", "both"], default="both",
                    help="off: keyword rules only; configured: the LLM in Settings; both: compare (default)")
    ap.add_argument("--case", action="append", help="only this case key (repeatable)")
    args = ap.parse_args(argv)
    from secforce_agent.metadata import AgentSessionLocal

    db = AgentSessionLocal()
    try:
        runs = ["off", "configured"] if args.llm == "both" else [args.llm]
        evs = [evaluate(db, llm=m, keys=args.case) for m in runs]
        for ev in evs:
            print(report(ev) + "\n")
        if len(evs) == 2:
            print("Summary: " + " | ".join(f"LLM {e['llm']} ({e['provider']}) {e['passed']}/{e['scored']}" for e in evs))
        return 0 if all(e["passed"] == e["scored"] for e in evs) else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
