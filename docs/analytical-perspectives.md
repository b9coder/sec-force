# Analytical perspectives

Every capability in the Analytical Intelligence Catalog answers one of four questions. Its primary perspective is
`analytics_type`. `analytics_perspectives` lists every perspective it supports, primary first.

| Perspective | Question | What counts as an output |
|---|---|---|
| Descriptive | What happened? | An outcome measured against peers or a baseline. |
| Diagnostic | Why did it happen? | A driver isolated with evidence, against a stated threshold. |
| Predictive | What is likely to happen? | A forecast or probability whose method passed a backtest on held-out history, with its horizon and interval. |
| Prescriptive | What should we do? | Ranked actions, each with why, the evidence and the constraints. |

## Capability metadata

The capability model (`secforce_shared.models.Capability`, migration `c4d5e6f7a8b9`) carries these fields for the perspectives. They add to the existing ones (business objective, required entities, relationships, attributes and metrics, methodology, detection criteria, evidence and validation requirements, expected output, follow-ups):

| Field | Meaning |
|---|---|
| `analytics_type` | Primary perspective: descriptive, diagnostic, predictive or prescriptive. |
| `analytics_perspectives` | Every perspective the capability informs, primary first. |
| `business_questions` | The business questions it answers. |
| `history_requirements` | `min_history_days`, `granularity`, `windows`, and a `note`. |
| `limitations` | What the method cannot see or assumes. |
| `confidence_requirements` | What must hold before the output is trusted. |

The existing `category` field is a separate axis. It records the kind of request (retrieval, descriptive, comparative, diagnostic, discovery) and is used to classify requests. It is not the analytical perspective.

The Vulnerability Management capabilities are classified in `domains/vulnerability/studio.perspectives.yaml`. The
studio loader applies these annotations to capabilities that were not edited in the UI, like the other studio
annotations. The new capabilities are defined in `domains/vulnerability/capabilities.perspectives.yaml`.

## Vulnerability Management catalog

| Type | Capabilities |
|---|---|
| Descriptive (14) | VM-001, VM-002, VM-003, VM-005, VM-006, VM-007, VM-008, VM-009, VM-011, VM-012, VM-016, VM-017, VM-018, VM-020 |
| Diagnostic (8) | VM-004, VM-010, VM-013, VM-014, VM-015, VM-019, VM-021, VM-D01 |
| Predictive (4, new) | VM-022 SLA Breach Prediction, VM-023 Vulnerability Backlog Forecast, VM-024 Remediation Delay Prediction, VM-025 Risk Exposure Forecast |
| Prescriptive (4, new) | VM-026 Risk-Based Remediation Prioritization, VM-027 Remediation Sequencing, VM-028 Remediation Resource Allocation, VM-029 Remediation Bottleneck Resolution |

Several existing capabilities also support a secondary perspective:

- VM-001, VM-002, VM-003 and VM-018 also support diagnostic.
- VM-013 and VM-016 also support prescriptive.

None of the new capabilities duplicates an existing one. Each one answers a question that no existing capability answers:

- VM-022 predicts future SLA breaches. VM-003 reports past breaches.
- VM-023 forecasts the backlog. VM-005 measures backlog growth so far.
- VM-024 projects clearance time. VM-010 detects a past drop in throughput.
- VM-025 forecasts exposure. VM-009 measures exposure so far.
- VM-026 to VM-029 turn findings into ranked actions:
  - VM-026 works per finding.
  - VM-027 works per component, where VM-021 and VM-018 find the slow and widespread components.
  - VM-028 works on capacity, where VM-013 finds the load imbalance.
  - VM-029 works per server, where VM-014 finds the blocked work.

## Methods

The registered functions are in `agent/secforce_agent/analytics/perspectives.py`. They are deterministic and the same data always gives the same result: the bootstrap uses a fixed seed. The shared playbook templates are `prediction_analysis` and `recommendation_analysis`, in `domains/_shared/playbooks.yaml`. Neither template has a language-model step.

| Capability | Method | Backtest / validation |
|---|---|---|
| VM-022 | Kaplan-Meier time-to-fix survival per severity, with open findings censored. P(breach) = S(due age) / S(current age). Expected breaches per application, with an 80% interval from the sum of Bernoulli variances. | The clock is rewound 90 days and the findings due within 30 days are scored with the data known then. The method is validated when its Brier score beats the base-rate Brier score on at least 20 findings. |
| VM-023, VM-025 | A linear trend and a no-change forecast are fitted on twelve 30-day snapshots. The method with the lower error on the last 3 snapshots is used, with an 80% prediction interval. | Per series: validated when the error is at most 25% and the interval held at least half of the held-out snapshots. Series that fail are listed and not forecast. |
| VM-024 | Bootstrap of the last 26 weeks of fixes (2,000 simulations), giving the weeks to clear today's open backlog (a lower bound, since new findings are not added) and the fixes expected in the next 13 weeks. | The same simulation is run from 13 weeks ago. It is validated when the 80% interval held the actual fixes for at least 60% of teams. |
| VM-026 | Transparent score: CVSS × criticality weight × exposure × urgency. Accepted risks are excluded. | Every factor of the score must be present. Each ranked finding gets its why (the factors) and its constraints (blocked, fix assigned to another team, no ticket). |
| VM-027, VM-029 | Findings are grouped into one action per component (VM-027) or per blocking server (VM-029). Actions are ordered by the risk they remove, with a cumulative share. | Every action lists what it clears, the teams to coordinate and the recorded blocking reasons. |
| VM-028 | Required pace = inflow per week + overdue findings / 13 weeks. Gap = required pace − current pace. Teams with spare pace are suggested as sources. | The required pace, gap and sources are shown per team. Skill transfer is stated as a constraint. |

A predictive signal carries a `prediction` block with these fields:

- method;
- horizon and target date;
- interval level;
- per-entity estimate, low, high and current value;
- backtest;
- an uncertainty statement in plain words;
- the series that were not validated.

A prescriptive signal carries a `recommendation` block with:

- the ranked actions, each with its why, evidence, constraints and impact;
- the basis of the score;
- the expected impact;
- the general constraints.

The confidence of these signals comes from the backtest, or from how complete the ranking inputs are. It does not come from peer deviation.

## Trust rules

- A prediction is reported only when its method passed its backtest. When the backtest fails, the run stops with the reason, for example "No validated prediction: Treasury Tech: backtest error 42% above the 25% limit". No prediction is shown.
- Every prediction states its interval and horizon. The narrative prompt requires the range and horizon and forbids presenting a single number as a certainty.
- Every recommendation states why, the evidence and the constraints.
- A hypothesis from the language model stays in `hypotheses`. It is never a prediction or a recommendation, and a hypothesis is never material (see below).

## The agent

One agent serves every perspective (`agent/secforce_agent/agents/perspectives.py`). There is no agent per type.

1. **Which perspective is asked.** `asked_perspectives(question)` reads the question. Prescriptive: "what should we", "prioritize", "fix first", "allocate", "unblock". Predictive: "will", "likely", "forecast", "next 30 days". Diagnostic: "why", "cause", "driver". Otherwise the question is descriptive.
2. **Selection.** A capability whose primary perspective is the one asked gets +15; one that supports it gets +6. When no matched capability gives the asked perspective as its primary output, the best capability of that type in scope is added.
3. **Complementary outcomes.** At most `limits.max_complementary_per_run` (default 2) capabilities from perspectives not yet covered run alongside, at most one per perspective. They are chosen by:
   - relevance: a follow-up of a selected capability, shared entities, keyword matches;
   - readiness: `check_executable`;
   - cost: playbook steps and history needed.

   Discovery runs and grouping questions do not add any.
4. **Materiality.** A complementary outcome is shown only when all of these hold:
   - it is not a hypothesis;
   - a prediction passed its backtest;
   - its confidence is at least 0.6;
   - its severity is high or critical, or its priority is at least 45.

   Other complementary outcomes are dropped. The trail records them with the reason, under "validate signals".
5. **Answer.** Direct answers come first. Complementary outcomes follow under **Also worth knowing** in the chat and the narrative. The LLM brief tags each result with its perspective and gives the prediction range or the ranked actions.

## UI

- Every signal card shows its perspective badge. Predictive cards show the prediction table with the interval, horizon, method, backtest and uncertainty. Prescriptive cards show the ranked actions with why, constraints, evidence and impact.
- The chat groups complementary outcomes under "Also worth knowing: other analytical perspectives".
- In the admin Analytical Catalog:
  - a Type column;
  - four perspective filters with counts. A capability is counted under every perspective it supports.
- Each capability's detail page has these cards:
  - Analytical perspective, with its trust rule;
  - Requirements: entities, relationships, metrics, history and evidence;
  - Method & criteria;
  - Outputs & evidence;
  - Limitations & confidence;
  - Follow-ups.
- The capability form edits the type, the supporting perspectives, the business questions, the limitations and the confidence requirements.
- `GET /api/capabilities?analytics_type=predictive` filters by perspective, secondary perspectives included.

## Tests

- `agent/tests/test_perspectives.py`:
  - every perspective is present;
  - predictions are backtested, carry intervals and contain no hypotheses;
  - VM-022 beats the base rate;
  - a failed backtest gives no prediction;
  - recommendations carry why, evidence and constraints;
  - questions select by perspective;
  - complementary outcomes are limited and material;
  - hypotheses are never material.
- `agent/tests/test_capabilities.py` runs VM-001 to VM-029 end to end.
- `tests/e2e/test_api.py::test_capabilities_filter_by_analytical_perspective` tests the API filter.
- Web tests:
  - `shared/web/src/__tests__/Perspectives.test.tsx` (cards);
  - `admin/web/src/__tests__/AnalyticalPerspectives.test.tsx` (filters and detail cards);
  - `chat/web/src/__tests__/Perspectives.test.tsx` (grouping).
