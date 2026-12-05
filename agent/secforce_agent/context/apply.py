"""Apply retrieved security context to an analysis of applications (rank, profile, comparison) and to insights.

What each category does:

* Security Definitions / Classification Criteria with conditions: classify records (yes / no / not determined), with
  the rules that held and the criteria that could not be checked.
* Risk and Prioritization Rules: `elevate_priority` adds points to the ranking score of applications with confirmed
  matches (matches that cannot be confirmed are reported as potential); `preserve_severity` is a guardrail that keeps
  technical severity visible and reports critical findings on less exposed assets as still critical.
* Interpretation Guidance: flags potential signals (never confirmed findings) per application or across the estate.
* Policies and Exceptions: `exclude_from_backlog` removes vulnerabilities covered by valid exceptions from overdue and
  aged counts; `escalate` / `require` report exceptions that are not valid.

Every definition used is cited with its version, and every criterion the data cannot support is reported as missing.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from secforce_agent.context.evaluate import FALSE, TRUE, UNKNOWN, ContextEvaluator, EvalResult
from secforce_agent.context.items import ContextItem

VALUE_TEXT = {TRUE: "yes", FALSE: "no", UNKNOWN: "not determined"}


class ContextApplication:
    def __init__(self, executor, ontology, items: list[ContextItem], why: dict[str, list[str]], as_of: date,
                 subject: str = "application") -> None:
        self.items = items
        self.why = why
        self.subject = subject
        self.ev = ContextEvaluator(executor, ontology, items, as_of)
        self.uses: dict[str, list[str]] = {i.key: [] for i in items}
        self.notes: dict[str, list[str]] = {i.key: [] for i in items}
        self.status: dict[str, str] = {}
        self.missing: dict[str, set[str]] = {}
        self.facts: list[dict[str, Any]] = []
        self.signals: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ bookkeeping
    def _use(self, it: ContextItem, use: str, note: str | None = None, status: str = "applied") -> None:
        if use not in self.uses[it.key]:
            self.uses[it.key].append(use)
        if note and note not in self.notes[it.key]:
            self.notes[it.key].append(note)
        rank = {"applied": 3, "partially_applied": 2, "not_evaluable": 1, "referenced": 0}
        if rank.get(status, 0) >= rank.get(self.status.get(it.key, "referenced"), 0):
            self.status[it.key] = status

    def _record_missing(self, it: ContextItem, res: EvalResult) -> None:
        for m in res.unavailable:
            self.missing.setdefault(m, set()).add(it.ref)

    def _by(self, pred) -> list[ContextItem]:
        return [i for i in self.items if pred(i)]

    def _to_subject(self, res: EvalResult, which: str = "true") -> pd.Series:
        """Count of records per subject (application) for one result: confirmed (`true`) or `potential`."""
        if res.values is None:
            return pd.Series(dtype=float)
        ids = res.ids(TRUE) if which == "true" else res.potential_ids()
        if res.entity == self.subject:
            return pd.Series(1, index=pd.Index(ids, dtype=str))
        p = self.ev.pairs(self.subject, res.entity)
        if p is None:
            return pd.Series(dtype=float)
        return p[p["dst"].isin(set(ids))].groupby("src").size()

    # ------------------------------------------------------------------ 1. exceptions (before the model is built)
    def backlog_exclusions(self) -> set[str]:
        """Vulnerability ids covered by a valid exception under a published `exclude_from_backlog` policy."""
        out: set[str] = set()
        for it in self._by(lambda i: i.action == "exclude_from_backlog"):
            res = self.ev.evaluate(it)
            self._record_missing(it, res)
            if res.values is None:
                self._use(it, "exceptions", "Not applied: " + "; ".join(res.unavailable), "not_evaluable")
                continue
            ids = res.ids(TRUE)
            out |= set(ids)
            if ids:
                self._use(it, "exceptions", f"{len(ids)} vulnerabilities covered by a valid exception are left out of overdue and aged counts "
                                            "(their severity is still counted)")
            else:
                why = "; ".join(res.unavailable) if res.unavailable else "no exception met every validity requirement"
                self._use(it, "exceptions", f"No vulnerability is excluded: {why}. Nothing was treated as an accepted risk.",
                          "partially_applied" if res.unavailable else "applied")
        for it in self._by(lambda i: i.category == "policy_exception" and i.action in ("escalate", "require") and i.label):
            res = self.ev.evaluate(it)
            self._record_missing(it, res)
            if res.values is None:
                self._use(it, "exceptions", "Exception records are not available: " + "; ".join(res.unavailable), "not_evaluable")
                continue
            c = res.counts()
            if it.action == "escalate":
                if c["true"]:
                    self._use(it, "exceptions", f"{c['true']} of {c['total']} exceptions are expired or unapproved: not valid exclusions; escalate them")
                    self.facts.append({"text": f"{c['true']} exceptions are expired or unapproved and are not treated as exclusions.", "source": it.ref})
                else:
                    self._use(it, "exceptions", "No expired or unapproved exceptions found")
            else:
                note = f"{c['true']} of {c['total']} exceptions meet every validity requirement"
                if res.unavailable:
                    note += f"; {c['unknown']} cannot be confirmed ({'; '.join(res.unavailable)})"
                self._use(it, "exceptions", note, "partially_applied" if res.unavailable else "applied")
        return out

    # ------------------------------------------------------------------ 2. classifications
    def classification_items(self) -> list[ContextItem]:
        return self._by(lambda i: i.label and i.conditions and i.entity == self.subject and i.category in ("security_definition", "classification_criteria"))

    def classify(self, ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}
        for it in self.classification_items():
            res = self.ev.evaluate(it)
            self._record_missing(it, res)
            if res.values is None:
                self._use(it, "classification", "Not evaluable: " + "; ".join(res.unavailable), "not_evaluable")
                continue
            c = res.counts()
            note = f"{c['true']} of {c['total']} {self.subject.replace('_', ' ')}s classified {it.term}"
            if res.unavailable:
                note += " on the criteria that can be checked (" + "; ".join(res.unavailable) + ")"
            self._use(it, "classification", note, "partially_applied" if res.unavailable else "applied")
            defn = next((d for d in self.items if d.category == "security_definition" and it.key in (d.spec.get("references") or [])), None)
            if defn:
                self._use(defn, "classification", f"Defined by {it.ref}")
            for rid in ids:
                v = res.value(rid)
                out[rid].append({"label": it.label, "term": it.term, "value": VALUE_TEXT.get(v, "not determined"),
                                 "basis": res.basis(rid), "partial": bool(res.unavailable), "source": it.ref, "key": it.key})
        return out

    def record_counts(self, ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Per subject: how many linked records (e.g. vulnerabilities) each definition classifies, for open records."""
        out: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}
        for it in self._by(lambda i: i.label and i.conditions and i.entity != self.subject and i.category == "security_definition"):
            res = self.ev.evaluate(it)
            self._record_missing(it, res)
            if res.values is None:
                continue
            f = self.ev.frame(it.entity)
            vals = res.values
            if f is not None and "status" in f.columns:  # count what is still open, whatever the definition covers
                vals = vals[f["status"].reindex(vals.index).astype(str).str.lower().eq("open")]
            per = self._to_subject(EvalResult(item=it, entity=it.entity, values=vals))
            self._use(it, "classification", f"{int((vals == TRUE).sum())} open {it.entity.replace('_', ' ')} records classified {it.term}")
            for rid in ids:
                out[rid].append({"label": it.label, "term": it.term, "count": int(per.get(rid, 0)), "source": it.ref})
        return out

    # ------------------------------------------------------------------ 3. prioritisation
    def adjustments(self) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
        """(confirmed score adjustments, potential matches) per subject id, from `elevate_priority` rules."""
        adj: dict[str, list[dict[str, Any]]] = {}
        pot: dict[str, list[dict[str, Any]]] = {}
        for it in self._by(lambda i: i.action == "elevate_priority"):
            res = self.ev.evaluate(it)
            self._record_missing(it, res)
            if res.values is None:
                self._use(it, "prioritisation", "Not evaluable: " + "; ".join(res.unavailable), "not_evaluable")
                continue
            pts = float(it.effect.get("points") or 0)
            conf, potential = self._to_subject(res, "true"), self._to_subject(res, "potential")
            for rid, n in conf.items():
                adj.setdefault(str(rid), []).append({"key": it.key, "name": it.name, "version": it.version, "points": pts, "count": int(n),
                                                     "text": f"+{pts:g}: {int(n)} {it.entity.replace('_', ' ')}(s) meet '{it.name}' (v{it.version})"})
            for rid, n in potential.items():
                pot.setdefault(str(rid), []).append({"key": it.key, "name": it.name, "version": it.version, "count": int(n),
                                                     "text": f"{int(n)} {it.entity.replace('_', ' ')}(s) meet every checkable condition of '{it.name}', "
                                                             f"but {'; '.join(res.unavailable)}: potential, not applied"})
            note = f"{len(conf)} {self.subject}s raised by {pts:g} points" if len(conf) else "no confirmed matches"
            if res.unavailable:
                note += f"; {len(potential)} {self.subject}s are potential matches that cannot be confirmed ({'; '.join(res.unavailable)})"
            self._use(it, "prioritisation", note, "partially_applied" if res.unavailable else "applied")
        return adj, pot

    def guardrails(self) -> None:
        for it in self._by(lambda i: i.action == "preserve_severity"):
            if not it.conditions:
                self._use(it, "guardrail", "Technical severity is shown unchanged; context changes priority only")
                continue
            res = self.ev.evaluate(it)
            self._record_missing(it, res)
            if res.values is None:
                self._use(it, "guardrail", "Not evaluable: " + "; ".join(res.unavailable), "not_evaluable")
                continue
            n = res.counts()["true"]
            self._use(it, "guardrail", f"{n} {it.entity.replace('_', ' ')} record(s) match and keep their classification")
            if n:
                first = (it.spec.get("definition") or "").split(". ")[0].rstrip(".")
                self.facts.append({"text": f"{n} {it.entity.replace('_', ' ')} record(s) match '{it.name}': {first}.", "source": it.ref})

    # ------------------------------------------------------------------ 4. interpretation guidance
    def interpret(self, ids: list[str], names: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}
        for it in self._by(lambda i: i.category == "interpretation_guidance" and i.conditions):
            res = self.ev.evaluate(it, self.subject if it.entity in (None, self.subject) else it.entity)
            self._record_missing(it, res)
            if res.values is None:
                self._use(it, "interpretation", "Not evaluable: " + "; ".join(res.unavailable), "not_evaluable")
                continue
            if res.estate is not None:
                e = res.estate
                tops = ", ".join(names.get(i, i) for i in e["top_ids"])
                if e["holds"]:
                    text = (f"Potential signal: the top {e['top_n']} applications ({tops}) hold {e['share']:.0%} of "
                            f"{'overdue critical vulnerabilities' if 'overdue' in str(it.spec) else 'the measure'} "
                            f"({e['total']:g} in all). {it.spec.get('definition', '').split('.')[0]}.")
                    self.signals.append({"text": text, "source": it.ref, "kind": "potential_signal"})
                    self._use(it, "interpretation", f"Holds: top {e['top_n']} share {e['share']:.0%}")
                else:
                    self._use(it, "interpretation", f"Does not hold: top {e['top_n']} share {e['share']:.0%} (threshold {e['threshold']:.0%})")
                continue
            hits = res.ids(TRUE)
            self._use(it, "interpretation", f"{len(hits)} {self.subject}s show this pattern (potential signals, not confirmed findings)")
            for rid in ids:
                if res.value(rid) == TRUE:
                    out[rid].append({"key": it.key, "name": it.name, "version": it.version, "kind": "potential_signal",
                                     "text": f"Potential signal ({it.name}): " + "; ".join(res.basis(rid)), "guidance": it.spec.get("definition", "")})
        return out

    # ------------------------------------------------------------------ summary for the answer
    def block(self) -> dict[str, Any]:
        used = []
        for it in self.items:
            st = self.status.get(it.key, "referenced")
            used.append({**it.brief(), "why_selected": self.why.get(it.key, []), "used_for": self.uses.get(it.key, []), "status": st,
                         "notes": self.notes.get(it.key, [])})
        return {"items": used, "missing_data": [{"what": k, "needed_by": sorted(v)} for k, v in self.missing.items()],
                "facts": self.facts, "signals": self.signals, "as_of": str(self.ev.as_of), "queries": self.ev.queries,
                "samples_in_use": sum(1 for i in self.items if i.spec.get("sample"))}
