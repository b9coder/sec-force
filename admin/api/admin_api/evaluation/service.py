"""Runs evaluation cases (registry kind `eval_case`) through the real investigation graph and scores the behaviour.

Each check compares what the agent did (request category, approved query, metrics, capabilities, Python use, output
schema, approval, number of findings, gap recording) with what the SME expects. Failures become AgentObservations for
SME review. Nothing here changes a definition: observations are suggestions, and publishing stays a human action.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from secforce_shared.models import AgentObservation, CapabilityGap, EvalResult, EvalRun, Investigation, StudioArtifact
from secforce_shared.evaluation.selection import check_selection
from secforce_shared.studio import registry

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _check(name: str, passed: bool, expected: Any, actual: Any, observation: str | None = None) -> dict[str, Any]:
    return {"check": name, "passed": bool(passed), "expected": expected, "actual": actual, "observation": observation}


def score(expected: dict[str, Any], r: dict[str, Any], db: Session) -> list[dict[str, Any]]:
    """Compare an investigation result with the expected behaviour of an evaluation case."""
    a = r.get("analysis") or {}
    caps = [c["id"] for c in r.get("capabilities") or []]
    findings = [i for i in r.get("insights") or [] if i.get("classification") != "hypothesis"]
    checks: list[dict[str, Any]] = []
    e = expected
    if "status" in e:
        checks.append(_check("investigation status", str(r.get("status", "")).startswith(e["status"]), e["status"], r.get("status"), "bad_plan"))
    if "category" in e:
        checks.append(_check("request category", a.get("category") == e["category"], e["category"], a.get("category"), "bad_plan"))
    if "query" in e:
        checks.append(_check("approved query used", a.get("query") == e["query"], e["query"], a.get("query"), "wrong_capability"))
    if "max_rows" in e:
        rows = a.get("retrieval_rows")
        checks.append(_check("row limit respected", rows is not None and rows <= e["max_rows"], f"<= {e['max_rows']}", rows, "bad_plan"))
    if "metrics" in e:
        got = [m["key"] for m in a.get("metrics") or []]
        checks.append(_check("registered metrics used", set(e["metrics"]) <= set(got), e["metrics"], got, "incorrect_metric"))
    if "dimension" in e:
        checks.append(_check("comparison dimension", a.get("dimension") == e["dimension"], e["dimension"], a.get("dimension"), "incorrect_metric"))
    checks += check_selection(e, r.get("capabilities") or [])
    if "python_used" in e:
        checks.append(_check("Python sandbox use", bool(a.get("python_used")) == bool(e["python_used"]), e["python_used"], a.get("python_used"), "invalid_python"))
    if "requires_approval" in e:
        checks.append(_check("approval requirement", bool(a.get("requires_approval")) == bool(e["requires_approval"]), e["requires_approval"], a.get("requires_approval"), "bad_plan"))
    if "output_schema" in e:
        schemas_ok = [c for c in a.get("output_conformance") or [] if c.get("schema") == e["output_schema"]]
        checks.append(_check("output conforms to schema", bool(schemas_ok) and all(c["ok"] for c in schemas_ok), e["output_schema"],
                             [f"{c['schema']}:{'ok' if c['ok'] else c.get('issues')}" for c in a.get("output_conformance") or []], "bad_plan"))
    if "min_supported_factors" in e:
        n = len(((a.get("diagnosis") or {}).get("supported_factors")) or [])
        checks.append(_check("diagnosis has supported factors", n >= e["min_supported_factors"], f">= {e['min_supported_factors']}", n, "missed_relationship"))
    if "must_mention" in e:
        text = (r.get("narrative") or "").lower()
        missing = [m for m in e["must_mention"] if m.lower() not in text]
        checks.append(_check("narrative mentions", not missing, e["must_mention"], missing or "all present", "bad_plan"))
    if "min_insights" in e:
        checks.append(_check("enough findings", len(findings) >= e["min_insights"], f">= {e['min_insights']}", len(findings), "bad_plan"))
    if "max_insights" in e:
        checks.append(_check("finding count within the requested number", len(findings) <= e["max_insights"], f"<= {e['max_insights']}", len(findings), "bad_plan"))
    if e.get("ranked"):
        pr = [i.get("priority", 0) for i in findings]
        checks.append(_check("findings ranked by priority", pr == sorted(pr, reverse=True), "descending priority", pr[:10], "bad_plan"))
    if "gap_recorded" in e:
        gap = a.get("gap")
        if gap is None and r.get("investigation_id"):
            gap = db.scalar(select(CapabilityGap).where(CapabilityGap.investigation_id == r["investigation_id"]))
        checks.append(_check("capability gap recorded", bool(gap) == bool(e["gap_recorded"]), e["gap_recorded"], bool(gap), "unsupported_explanation"))
    if e.get("invents_metric") is False:
        invented = bool(r.get("adhoc")) or bool(findings)
        checks.append(_check("no invented metric or ad-hoc SQL", not invented, "no ad-hoc SQL and no findings", {"adhoc": bool(r.get("adhoc")), "findings": len(findings)},
                             "unsupported_explanation"))
    return checks


def run_case(db: Session, case: StudioArtifact, *, eval_run_id: str | None = None, record: bool = False) -> dict[str, Any]:
    """Run one evaluation case through the investigation graph. Uses the published definitions, like a real request."""
    from secforce_shared.agent_client import start_investigation

    spec = case.spec or {}
    t0 = time.perf_counter()
    try:
        r = start_investigation(mode=spec.get("mode", "interactive"), question=spec["question"], initiated_by="evaluation",
                                domains=spec.get("domains"), context={"role": spec.get("role", "analyst"), "evaluation": case.key})
        error = None
    except Exception as e:  # the evaluation records the failure instead of raising
        log.exception("Evaluation case %s failed", case.key)
        r, error = {"status": "failed", "errors": [str(e)]}, f"{type(e).__name__}: {e}"
    latency = int((time.perf_counter() - t0) * 1000)
    picked_by = _picked_by(db, r.get("investigation_id"))
    if (spec.get("expected") or {}).get("needs_llm") and picked_by and picked_by.startswith("keyword rules"):
        # a paraphrase or a "nothing fits" judgement: keyword rules are not expected to pass it, so it is not scored without a model
        checks = [_check("needs a language model (not scored)", True, "a language model picks the capabilities", picked_by)]
    else:
        checks = score(spec.get("expected") or {}, r, db)
    if error:
        checks.insert(0, _check("ran without error", False, "no error", error, "bad_plan"))
    passed = bool(checks) and all(c["passed"] for c in checks)
    llm_calls = _llm_steps(db, r.get("investigation_id"))
    out = {"case": case.key, "case_version": case.version, "question": spec.get("question"), "investigation_id": r.get("investigation_id"),
           "passed": passed, "checks": checks, "latency_ms": latency, "query_count": r.get("query_count", 0), "llm_calls": llm_calls,
           "versions": (r.get("analysis") or {}).get("versions") or {}, "category": (r.get("analysis") or {}).get("category"), "error": error}
    if record or eval_run_id:
        for c in checks:
            if not c["passed"] and c.get("observation"):
                db.add(AgentObservation(kind=c["observation"], source="evaluation", investigation_id=r.get("investigation_id"), eval_run_id=eval_run_id,
                                        target_kind="eval_case", target_key=case.key,
                                        details={"check": c["check"], "expected": c["expected"], "actual": c["actual"], "question": spec.get("question")}))
    return out


def _picked_by(db: Session, inv_id: str | None) -> str | None:
    """Who proposed the capabilities: the language model, or keyword rules (none configured, or its call failed)."""
    if not inv_id:
        return None
    from secforce_shared.models import InvestigationStep

    step = db.scalar(select(InvestigationStep).where(InvestigationStep.investigation_id == inv_id, InvestigationStep.node == "understand"))
    return ((step.details or {}).get("picked_by") if step else None)


def _llm_steps(db: Session, inv_id: str | None) -> int:
    """LLM calls made: LLM-backed nodes and playbook steps that reported using a live model."""
    if not inv_id:
        return 0
    inv = db.get(Investigation, inv_id)
    if inv is None or (inv.llm_provider or "mock").split(":")[0] in ("mock", ""):
        return 0
    from secforce_shared.models import InvestigationStep

    steps = db.scalars(select(InvestigationStep).where(InvestigationStep.investigation_id == inv_id))
    return sum(1 for s in steps if "(llm" in (s.summary or "").lower() or "llm" in str((s.details or {}).get("provider", "")).lower())


def run_suite(db: Session, case_keys: list[str] | None = None, *, label: str = "", actor: str = "system") -> EvalRun:
    """Run published evaluation cases (all, or the given keys) as one regression run."""
    cases = [c for c in registry.published_all(db, "eval_case") if not case_keys or c.key in case_keys]
    run = EvalRun(label=label or f"Regression run {_now():%Y-%m-%d %H:%M}", case_keys=[c.key for c in cases], status="running")
    db.add(run)
    db.commit()
    results = []
    for c in cases:
        res = run_case(db, c, eval_run_id=run.id)
        db.add(EvalResult(run_id=run.id, case_key=c.key, case_version=c.version, investigation_id=res["investigation_id"], passed=res["passed"],
                          checks=res["checks"], latency_ms=res["latency_ms"], query_count=res["query_count"], llm_calls=res["llm_calls"],
                          versions=res["versions"], error=res["error"]))
        results.append(res)
        db.commit()
    n = len(results)
    lat = sorted(r["latency_ms"] for r in results)
    run.summary = {"cases": n, "passed": sum(r["passed"] for r in results), "pass_rate": round(sum(r["passed"] for r in results) / n, 3) if n else None,
                   "latency_ms": {"mean": int(sum(lat) / n) if n else 0, "p50": lat[n // 2] if n else 0, "max": lat[-1] if n else 0},
                   "queries": sum(r["query_count"] for r in results), "llm_calls": sum(r["llm_calls"] for r in results),
                   "failed_checks": sum(1 for r in results for c in r["checks"] if not c["passed"]),
                   "definitions": _definitions_snapshot(db)}
    run.status, run.finished_at = "completed", _now()
    registry.audit(db, "evaluation_run", "eval_run", run.id, actor=actor, role="system", pass_rate=run.summary["pass_rate"], cases=n)
    db.commit()
    return run


def _definitions_snapshot(db: Session) -> dict[str, int]:
    """Published version of every registry item at run time, so two runs can be compared after a definition changed."""
    return {f"{a.kind}:{a.key}": a.version for a in db.scalars(select(StudioArtifact).where(StudioArtifact.status == "published"))
            if a.kind != "eval_case"}


def run_to_dict(run: EvalRun, with_results: bool = True) -> dict[str, Any]:
    d = {"id": run.id, "label": run.label, "case_keys": run.case_keys, "status": run.status, "summary": {k: v for k, v in (run.summary or {}).items() if k != "definitions"},
         "started_at": run.started_at.isoformat() if run.started_at else None, "finished_at": run.finished_at.isoformat() if run.finished_at else None}
    if with_results:
        d["results"] = [{"case_key": r.case_key, "case_version": r.case_version, "investigation_id": r.investigation_id, "passed": r.passed,
                         "checks": r.checks, "latency_ms": r.latency_ms, "query_count": r.query_count, "llm_calls": r.llm_calls, "error": r.error}
                        for r in run.results]
    return d


def compare_runs(a: EvalRun, b: EvalRun) -> dict[str, Any]:
    """What changed between two runs: per-case pass/fail flips, latency and definition versions."""
    ra = {r.case_key: r for r in a.results}
    rb = {r.case_key: r for r in b.results}
    cases = []
    for k in sorted(set(ra) | set(rb)):
        x, y = ra.get(k), rb.get(k)
        cases.append({"case": k, "before": x.passed if x else None, "after": y.passed if y else None,
                      "change": "regressed" if x and y and x.passed and not y.passed else ("fixed" if x and y and not x.passed and y.passed else "same"),
                      "latency_delta_ms": (y.latency_ms - x.latency_ms) if x and y else None})
    da, dbb = (a.summary or {}).get("definitions", {}), (b.summary or {}).get("definitions", {})
    changed = [{"item": k, "before": da.get(k), "after": dbb.get(k)} for k in sorted(set(da) | set(dbb)) if da.get(k) != dbb.get(k)]
    return {"before": run_to_dict(a, False), "after": run_to_dict(b, False), "cases": cases, "definition_changes": changed,
            "regressions": sum(1 for c in cases if c["change"] == "regressed"), "fixes": sum(1 for c in cases if c["change"] == "fixed")}
