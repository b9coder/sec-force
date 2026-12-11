"""Follow-up evaluation: in a conversation that already shows signals, does each follow-up take the right path?

One conversation is seeded with an analysis of three signals (applications, components, servers). Each case is a
follow-up asked right after it, with the path it should take:

  records   the records themselves ("show me all vulns for Risk Service")
  signal    a drill-down into one of the signals ("tell me more about Risk Service")
  analysis  a new analytical question ("which apps require immediate attention")

Only the routing runs (signal resolution, then the follow-up decision), so the cases take seconds, with the language model
off (keyword rules), on (the configured provider) or both. `needs_llm` cases are wording the rules are not expected to
handle; they count only when a live model decides.

    python -m secforce_agent.agents.follow_up_eval --llm both          # in the agent container
"""
from __future__ import annotations

import argparse
import uuid
from typing import Any

from sqlalchemy.orm import Session

SEED_QUESTION = "Which applications, components and servers are slow to remediate?"
SEED_CAPABILITIES = ["VM-001", "VM-021", "VM-017"]
CASES: list[dict[str, Any]] = [
    {"key": "records_for_named_app", "question": "show me all vulns for {app}", "expected": "records"},
    {"key": "records_for_these", "question": "list the vulnerabilities for these applications", "expected": "records"},
    {"key": "export_named_app", "question": "export all vulnerabilities of {app} to csv", "expected": "records"},
    {"key": "needs_attention", "question": "show me apps which require immediate attention from vuln perspective", "expected": "analysis"},
    {"key": "new_question_teams", "question": "which teams miss their SLAs most often?", "expected": "analysis"},
    {"key": "tell_me_more_named", "question": "Tell me more about {app}", "expected": "signal"},
    {"key": "why_these", "question": "why are these applications slow to fix?", "expected": "signal"},
    {"key": "those_servers", "question": "What is happening with those servers?", "expected": "signal"},
    {"key": "question_form_records", "question": "what are the open critical vulns on {app}?", "expected": "records", "needs_llm": True},
    {"key": "details_records", "question": "give me the details of every vulnerability on {app}", "expected": "records", "needs_llm": True},
]


def seed(db: Session) -> tuple[str, dict[str, str]]:
    """A conversation with the seed analysis; the names the cases fill in."""
    from secforce_agent.agents.runner import start_investigation

    cid = f"eval-{uuid.uuid4().hex[:10]}"
    r = start_investigation(db, mode="interactive", question=SEED_QUESTION, capability_ids=SEED_CAPABILITIES, conversation_id=cid,
                            initiated_by="follow-up evaluation")
    apps = next(i for i in r["insights"] if i["capability_id"] == "VM-001")["affected_entities"]
    return cid, {"app": apps[0]["name"]}


def route(db: Session, rt: dict[str, Any], question: str, cid: str) -> dict[str, Any]:
    """The path a follow-up takes, and who decided it."""
    from secforce_agent.agents import data_request as dr
    from secforce_agent.investigation import follow_up
    from secforce_agent.investigation import runner as si

    res = si.route(db, question, {"investigation": {"latest": "analysis"}}, cid)
    if not res:
        return {"path": "records" if dr.wants_records(question, None, False) else "analysis", "decided_by": "not about a signal", "why": ""}
    d = follow_up.decide(db, rt, question, res)
    path = "signal" if d["path"] == "signal" else ("records" if d.get("kind") == "records" else "analysis")
    return {"path": path, "decided_by": d.get("decided_by"), "why": d.get("why") or ""}


def evaluate(db: Session, *, llm: str = "configured") -> dict[str, Any]:
    from secforce_agent.agents.llm import LLMClient
    from secforce_agent.agents.runner import _runtime

    rt = _runtime(db, None)
    if llm == "off":
        rt["llm"] = LLMClient({**rt["llm_cfg"], "provider": "mock"})
    cid, names = seed(db)
    live = rt["llm"].is_live
    results = []
    for c in CASES:
        q = c["question"].format(**names)
        try:
            got, error = route(db, rt, q, cid), None
        except Exception as e:  # one broken case must not hide the others
            db.rollback()
            got, error = {"path": None, "decided_by": None, "why": ""}, f"{type(e).__name__}: {str(e)[:200]}"
        scored = not (c.get("needs_llm") and (not live or got.get("decided_by") != "language model"))
        results.append({**c, "question": q, "got": got, "passed": got["path"] == c["expected"] and not error, "scored": scored, "error": error})
    scored = [r for r in results if r["scored"]]
    return {"llm": llm, "provider": rt["llm"].provider, "cases": len(results), "scored": len(scored), "passed": sum(r["passed"] for r in scored),
            "model_failures": sum(1 for r in results if "failed" in str(r["got"].get("why"))), "results": results}


def report(ev: dict[str, Any]) -> str:
    lines = [f"LLM {ev['llm']} ({ev['provider']}): {ev['passed']}/{ev['scored']} follow-ups routed correctly"
             + (f", {ev['cases'] - ev['scored']} model-only case(s) not scored" if ev["cases"] != ev["scored"] else "")]
    if ev["model_failures"]:
        lines.append(f"  WARNING: the language model failed on {ev['model_failures']} follow-up(s), so the rules decided")
    for r in ev["results"]:
        mark = "ok  " if r["passed"] else ("--  " if not r["scored"] else "FAIL")
        lines.append(f"  {mark} {r['key']}: expected {r['expected']}, got {r['got']['path']} ({r['got']['decided_by']})"
                     + (f"  ERROR {r['error']}" if r["error"] else ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--llm", choices=["off", "configured", "both"], default="both")
    args = ap.parse_args(argv)
    from secforce_agent.metadata import AgentSessionLocal

    db = AgentSessionLocal()
    try:
        evs = [evaluate(db, llm=m) for m in (["off", "configured"] if args.llm == "both" else [args.llm])]
        for ev in evs:
            print(report(ev) + "\n")
        return 0 if all(e["passed"] == e["scored"] for e in evs) else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
