# Evidence-backed signal investigation

Every signal the agent reports can be investigated further, in any order, from the chat. A follow-up about a signal
("tell me more about these applications", "what is happening with those servers?", "are these servers contributing to
the application delays?") is answered from the signal's recorded evidence, inside its own investigation branch, with a
visible plan, governed queries, sandboxed statistics and a validation step. Findings that the investigation surfaces
become new signals linked to their parent. Links between signals record overlap and association, never causation.

The design document with the full target architecture is the Claude Doc "Evidence-Backed Signal Investigation".

## Concepts

| Concept | Stored as | What it holds |
|---|---|---|
| Signal | `insights` (new: `parent_id`, `branch_id`, `root_investigation_id`) | The finding. Top-level signals come from an analysis; child signals come from an investigation and point to their parent. |
| Evidence package | `signal_evidence` (one per signal) | Entity ids and their measured values, the record reference, metrics and baselines, time window, filters, detection (capability, criteria, thresholds), queries, provenance, versions (capability, playbook, metrics, security context, ontology), facts, interpretations, hypotheses and recommended questions kept apart, a sample, completeness, confidence, a fingerprint and the last revalidation. |
| Branch | `investigation_branches` (one per conversation and signal) | The line of investigation of one signal: title, entity key and ids, turns, last question, status. |
| Follow-up run | `investigations` with `mode = "drilldown"`, `branch_id`, `parent_id` (the original analysis) | Every follow-up is its own audited investigation: question, steps, plan, queries, Python runs, status, duration. |
| Link | `signal_links` | `child_of` (found while investigating), `overlaps` (shared entities), `associated_with` (measured association). `basis.causal` is always false. |

Evidence packages are written when an analysis records its signals (`agents/runner._evidence_packages`). A signal from
before this feature gets its package the first time it is investigated.

## How a follow-up runs

`investigation/runner.route` runs before the normal analysis pipeline. When the question refers to a signal already in
the conversation (or the request names one with `signal_id`), the drill-down graph runs; otherwise the question goes
to the normal pipeline unchanged.

The graph (`investigation/graph.py`, LangGraph):

1. **resolve_signal**: which signal is meant (`investigation/resolve.py`). In order: an explicit `signal_id`; a quoted
   title; "signal 2" or "the second signal"; the entity nouns of the question ("these applications", "the three
   components", "those servers"), narrowed by count, by entity names, by the active branch and by the latest analysis.
   A signal found inside another stands behind its parent unless named. A bare pronoun ("why are they flagged?")
   continues the active branch. When more than one signal still fits, the answer asks which one, with the candidates
   as options. Then the ask is read (`investigation/asks.py`): profile, compare, related, relation, explain or records,
   with the measures (glossary terms and metric names), an attribute breakdown and a trend.
2. **load_evidence**: the effective security policy, the role and sensitivity checks, the executor limits; the evidence
   package; on the first turn of a branch, and whenever the question asks if the finding still holds, the detection is
   re-run on the original window and compared (`evidence.revalidate`).
3. **resolve_entities**: the signal's entities, or the members the question names.
4. **plan_investigation**: the visible plan. Step kinds: measure, breakdown, trend, related, relation, records, explain,
   python, validate, signals, and gap (what cannot be measured, said up front).
5. **execute**: every value through the metric service (governed SQL, API or MCP sources), filtered to the signal's
   entities and compared with the whole population. Related entities come from the data (many-to-many), not from a
   fixed hierarchy: any metric that has the signal's entity as a filter and the target entity as a dimension links them.
6. **analyse**: peer deviation and concentration in the Python sandbox (`investigation/stats.py`, registered code).
7. **validate**: coverage, sample sizes, failed steps, revalidation status and completeness become the data gaps.
8. **record_findings**: child signals (with their own evidence packages) and links.
9. **respond**: the narrative keeps observed facts, interpretation, hypotheses to validate and data gaps in separate
   sections, and suggests next questions.

## Revalidation

| Status | Meaning |
|---|---|
| reproduced | The detection re-run on the original window returns the same entities and values (fingerprint matches). |
| changed | It still fires, but entities or values moved; the answer lists what moved. |
| not_reproduced | The detection no longer finds the signal on the original window. |
| unavailable | The re-run failed (source down, permission); the error is reported. |

Child signals are re-checked by re-running the metric requests that produced them.

## Chat UI

- Each signal card shows the entity count and the first names, a one-line evidence summary and an **Investigate** button.
- A drill-down answer shows the signal, the branch and turn, the evidence check, the window, the plan (expandable), the
  result tables, the links between signals, the supporting records with a paged inspector, and the evidence package
  (detection, criteria, window, filters, provenance, versions, queries, a re-check button).
- New signals found by the investigation show under the answer, each marked with its parent.
- The branch bar above the composer lists the conversation's investigations. Selecting one sends the next typed
  question to that signal.
- When a reference is ambiguous, the answer lists the candidate signals as buttons.

## Security

Follow-ups go through the same controls as any analysis: the effective policy, role and sensitivity checks, the
governed executor (read-only, allowlisted tables, row limits, query budget), the sandbox for Python, and the audit trail
(each follow-up is an investigation with its queries and steps).

## Tests

`agent/tests/test_signal_investigation.py` runs the acceptance scenarios end to end through the chat API on the sample
data: three independent signals with evidence packages; applications, components and servers investigated in any
order in separate branches; returning to a branch; comparing two named applications; related components and servers
with overlap; linking two signals as an association; child signals with their own evidence; the evidence and paged
supporting records; an ambiguous reference; the Investigate action; a changed finding; and an unrelated question going
to the normal pipeline. `chat/web/src/__tests__/SignalInvestigation.test.tsx` covers the UI.
