# Conversational exploration

Analytical questions ("Which applications are not remediating vulnerabilities effectively?") run the full
investigation pipeline and return insight cards. Exploration questions let the analyst move around the estate from
there: rank it, drill into one application, compare several, and keep going with follow-ups such as "these", "it" or
"the second one". Each step is a chat turn with its own plan, governed queries and trace.

## What you can ask

| Request | Example | View |
|---|---|---|
| Enterprise-wide ranking | "Show me the top four applications with the highest security concerns" | Ranked table |
| Remediation ranking | "Show me the top applications across the enterprise that are not getting remediated" | Ranked table (remediation lens) |
| Scoped ranking | "Top 5 riskiest applications in Insurance" | Ranked table, filtered by business unit |
| Drill-down | "Drill into Advisor API", "Tell me more about the second one", "why is it ranked so high?" | Application profile |
| Comparison | "Compare these applications and explain why they are considered high risk", "Compare Advisor API vs Policy Engine", "Compare the top 3" | Comparison |

In the UI, clicking an application in a ranked table drills into it, and ticking several rows and choosing
**Compare selected** compares them. Both send a chat message, so the conversation records every step.

## How a request is understood

`understand` first checks for an exploration request with deterministic rules (`agent/secforce_agent/exploration/intent.py`), so these
turns need no model call:

* **Compare**: compare, versus, vs, side by side. Targets are the applications named in the question or, for "these",
  the applications in the previous answer (up to six; "the top 3" takes the first three).
* **Drill-down**: an application named in the question with drill, details, tell me about, why is… (or a short
  question), an ordinal such as "the second one", or "it" after a drill-down.
* **Rank**: top, rank, highest, riskiest, worst or most at risk, about applications. "Top four" or "top 5" sets the
  size (default 10). A business unit named in the question filters the estate.
* **Lens**: remediation wording (remediated, overdue, aging, SLA, backlog, recurring, not getting fixed) selects the
  remediation lens; otherwise the security-concern lens.

If the rules don't match, the model's structured `Understanding` may still return `rank`, `drilldown` or `compare`
(with `lens` and `limit`); anything else goes through the normal investigation.

**Conversation focus.** Every answer stores a `focus` in its message metadata: the applications it showed (a ranking,
a comparison, a profile) or, after an analytical answer, the applications its top finding flagged. The next message
resolves "these", "it" and ordinals against it. A profile keeps the list it was opened from, so "open the third one"
still works after drilling in.

## How the analysis runs

The `explore` node (graph branch `understand → explore → generate_findings → respond`) uses
`ApplicationRiskModel` (`agent/secforce_agent/exploration/applications.py`):

1. **Governed SQL.** Four read-only queries load the application estate (with owners and teams), vulnerabilities,
   security findings, and the incidents linked to each application through servers and assets. Profiles add servers,
   third parties (through business services) and risk exceptions. Every query goes through the same validator and
   read-only executor as capabilities, and appears in the view's evidence.
2. **pandas metrics per application** (as of the dataset date): open critical and high, critical/high open more than
   90 days, open past SLA, SLA breach rate and remediation rate for vulnerabilities found in the last 180 days (at
   least 3 needed), median days to remediate, recurring vulnerabilities in the last year, backlog change over 90 days,
   open critical/high findings, linked incidents in the last 90 days, and business exposure (criticality, internet-facing).
3. **Scoring.** Each factor is normalised against the estate (value divided by the 90th percentile, capped at 1;
   rates used as they are; remediation rate inverted), weighted and summed to 0-100.

| Lens | Weights |
|---|---|
| Security concern (`risk`) | open critical 20%, exposure 14%, aged > 90 days 12%, past SLA 12%, linked incidents 12%, open findings 10%, SLA breach rate 8%, open high 6%, recurring 6% |
| Not getting remediated (`remediation`) | aged > 90 days 22%, past SLA 20%, SLA breach rate 16%, remediation rate 14%, days to remediate 10%, recurring 10%, backlog growth 8% |

The weighted terms are the score's **drivers**: every view explains a ranking with them ("6 critical/high
vulnerabilities open for more than 90 days (median 0)").

## Views

* **Ranked table**: rank, application, score, the lens's key metrics (red when worse than the enterprise median), the
  top driver, a stacked bar of what each score is made of, and how the score is built.
* **Application profile**: identity and owner; both scores with their enterprise rank; KPIs against the median; drivers
  for both lenses; contributing signals (metrics above the estate's 75th or 90th percentile, labelled potential or
  confirmed); open vulnerabilities; found-vs-remediated trend and open backlog; aging by severity; findings; incidents;
  servers, third parties and exceptions.
* **Comparison**: one card per application with both scores and why it is high risk; shared weaknesses (metrics where
  all are in the estate's worst quarter); a stacked bar of score composition; and a metric matrix against the median.

Each view carries its SQL and analysis steps. The narrative above it is written by the model from the view's facts only
(or by a template without a key), and follow-up suggestions continue the exploration.

## Drilling into a number

Every count in a view is a **figure**: the number, the record selection that defines it, and the ids that were counted.
`agent/secforce_agent/agents/drill.py` builds them (`attach_to_view`) for profile KPIs, ranked-table cells and comparison
matrix cells, and stores them in the conversation focus. A figure's selection is a data-request spec (target, anchor path
from the application, filters, conditions), so drilling re-runs the definition as governed SQL rather than trusting the
model's memory.

| Figure | Records | Selection |
|---|---|---|
| Open critical / open high | vulnerabilities | status open, that severity |
| Aged > 90 days | vulnerabilities | open critical/high, detected 91+ days before the as-of day (backlog excluded) |
| Past SLA | vulnerabilities | open, `sla_due_at` before the end of the as-of day (backlog excluded) |
| SLA breach rate, remediation rate | vulnerabilities | found in the last 180 days, breached / remediated (the rate is counted over these) |
| Days to remediate | vulnerabilities | remediated in the last 180 days |
| Recurring | vulnerabilities | recurring, found in the last 365 days |
| Open findings | security findings | open critical/high (scan and test results, separate from vulnerabilities) |

**Asking for them.** Numbers in the UI are underlined buttons that ask "Show the N … of App". Typed follow-ups resolve
too: "show 6 open critical vulns mentioned above" matches the figure whose count is 6 and whose qualifiers (critical,
open) are in the question; a named application narrows the pool; a tie between applications asks nothing and falls back.
Without a count, every qualifier of the figure must be present.

**Reconciliation.** The drilled records are compared with the ids that were counted, and the answer says so:
"✓ These are the 6 open critical vulnerabilities of Advisor API counted in the previous answer", or what was added or
removed since.

**Carried context.** A follow-up that refers back ("its high vulnerabilities", "these") but matches no figure keeps the
application in focus and says "Kept on Advisor API from the previous answer"; naming another application or asking
across the enterprise widens it.

To make a new number drillable, add its selection to `APPLICATION_FIGURES` and its counted ids to
`ApplicationRiskModel.figure`; `agent/tests/test_drill.py` checks every figure reconciles exactly.

## Extending it

The model is applications-only today. A new entity type needs a model class with the same `rank`, `profile` and
`compare` methods, its factors and lenses, and a branch in `explore`; the intent rules and the UI views are generic over
the view shapes.
