# Analytical capabilities

A capability is a governed, reusable analysis. It declares **what** it needs from the ontology, **how** it detects a signal, and **which playbook** runs it. The agent selects capabilities; analysts manage them in the Analytical Catalog (edit, test, activate or deactivate, restore versions).

## Anatomy

```yaml
- id: VM-002
  name: Remediation Velocity
  required_entities: [application, vulnerability]
  required_relationships: [application.has_vulnerability.vulnerability, application.managed_by.team]
  methodology: Mean days from detection to remediation … compared with the prior window and the peer distribution (z-score).
  detection_criteria: At least 3 fixes in the window and MTTR at least 1 standard deviation above the peer mean.
  playbook: ranked_entity_analysis
  keywords: [velocity, mean time to remediate, mttr, slow]
  parameters:
    lookback_days: 180
    query: |            # metric query, one row per entity
      SELECT a.application_id, a.name, … FROM secdata.applications a JOIN …
    stats_columns: [mttr_days]
    criteria: "fixed_recent >= 3 and mttr_days_z >= 1.0"     # executable, safe expression
    baseline_pairs: [[mttr_days, mttr_days_prior, higher_is_worse]]
    severity: {rules: [{when: "mttr_days >= 90 and criticality in ['critical','high']", level: high}], default: medium}
    title: "{count} applications remediate far slower than their peers"
    summary: "{top.name} takes {top.mttr_days} days on average …"
    metrics: [{column: mttr_days, label: Mean days to remediate, format: days}]
    trend_query: |      # time series for the flagged entities (:ids)
      SELECT … AS period, … AS value FROM … WHERE v.application_id = ANY(:ids) …
```

**Readiness.** Before a capability runs, `check_executable` verifies that its required entities exist and that its required relationships exist, are active and have an implementation. If not, the capability is listed as blocked, with the reason, and is not run.

**Versioning.** Every edit stores a snapshot in `capability_versions`. Restoring a version creates a new version, so history is never rewritten.

## Shared playbooks

| Playbook | Used for |
|---|---|
| `ranked_entity_analysis` | Rank entities on a metric query: population stats, then criteria, then baseline validation, then trend of the flagged set, then hypotheses, then the signal. Most capabilities use it. |
| `trend_deterioration_analysis` | A single enterprise-wide time series, gated on deterioration (for example incident volume or MTTR). |
| `distribution_shift_analysis` | Category shares in the current window versus the baseline (for example severity mix). |
| `remediation_effectiveness` | VM-001. A 14-step version of the procedure in the spec: inflow, remediation rate and backlog over 30, 60 and 90 days, peers, baselines and trend. |

## Signal quality

* **Evidence is required.** A signal without evidence rows is dropped by `validate_signals`.
* **Classification** (`score_signal`). A signal is *confirmed* when confidence is at least 0.6, data completeness at least 0.8, and the deviation is material (peer z-score at least 1, or persistence against the entity's own baseline at least 0.6). A signal that meets the detection criteria without that strength is *potential*. A *hypothesis* comes from LLM or rule reasoning or from cross-domain correlation, and its confidence is capped at 0.45.
* **Scoring** (`agent/secforce_agent/analytics/scoring.py`): business impact, security severity, trend deterioration, statistical deviation, persistence, confidence and data completeness are combined into a weighted priority from 0 to 100. Severity reflects impact; confidence reflects the strength of the evidence (deviation, persistence, completeness, sample size). They are never merged.

## Catalog (40 capabilities)

All 40 run against the sample data. In `tests/test_capabilities.py` each one is executed, and every signal is checked to have evidence, valid severity and confidence, and SQL. SOC-003 (mean time to detect) correctly reports **no** signal, because the sample data contains no detection slowdown.

### Vulnerability Management

| ID | Capability | Playbook | Detection criteria | Required relationships |
|---|---|---|---|---|
| VM-001 | Remediation Effectiveness | remediation_effectiveness | At least 8 vulnerabilities and either a lifetime remediation rate below 45%, or backlog growth of 3+ while remediating less than half of 90-day inflow. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-002 | Remediation Velocity | ranked_entity_analysis | At least 3 fixes in the window and mean time to remediate at least 1 standard deviation above the peer mean. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-003 | SLA Compliance | ranked_entity_analysis | At least 10 vulnerabilities, breach rate of 35% or more and at least 0.8 standard deviations above other teams. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-004 | Vulnerability Recurrence | ranked_entity_analysis | Two or more recurrences on an application. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-005 | Backlog Accumulation | ranked_entity_analysis | Backlog grew by 4 or more in the window and at least 6 vulnerabilities are open. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-006 | Vulnerability Trend Analysis | trend_deterioration_analysis | Recent average at least 25% above baseline with at least 2 detections per week. | `application.has_vulnerability.vulnerability` |
| VM-007 | Critical Vulnerability Concentration | ranked_entity_analysis | Three or more open critical vulnerabilities and either growth in the window or a critical/high business tier. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-008 | Aging Vulnerability Analysis | ranked_entity_analysis | Three or more critical/high vulnerabilities open for over 90 days (two for critical-tier applications). | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-009 | Risk Trend Analysis | trend_deterioration_analysis | Recent exposure at least 10% above baseline. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-010 | Remediation Trend Deviation | ranked_entity_analysis | Baseline of at least 1 fix per month, recent rate below half of baseline, and new vulnerabilities still arriving. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-011 | Owner Effectiveness | ranked_entity_analysis | At least 6 vulnerabilities and remediation rate 1.2 standard deviations below the owner mean. | `application.owned_by.application_owner`, `application.has_vulnerability.vulnerability` |
| VM-012 | Team Remediation Effectiveness | ranked_entity_analysis | Remediation rate 1 SD below the team mean, or time to fix 1.2 SD above it. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-013 | Workload Imbalance | ranked_entity_analysis | Open vulnerabilities per owner at least 1 SD above the team mean. | `application_owner.member_of.team`, `application.owned_by.application_owner`, `application.has_vulnerability.vulnerability` |
| VM-014 | Remediation Bottleneck Detection | ranked_entity_analysis | Three or more blocked tickets and blocked count or ticket age at least 1 SD above other teams. | `vulnerability.remediated_by.remediation`, `remediation.assigned_to.team` |
| VM-015 | Cross-Team Dependency Analysis | ranked_entity_analysis | At least 4 dependent fixes and cycle time at least 1.3x the same-team average. | `vulnerability.remediated_by.remediation`, `remediation.assigned_to.team`, `application.managed_by.team` |
| VM-016 | Critical Asset Exposure | ranked_entity_analysis | Two or more overdue critical/high vulnerabilities on an internet-facing or critical-tier application. | `application.has_vulnerability.vulnerability`, `application.managed_by.team` |
| VM-017 | Infrastructure Risk Concentration | ranked_entity_analysis | Five or more hosted applications and open vulnerability load at least 1.5 SD above the server mean. | `application.hosted_on.server`, `application.has_vulnerability.vulnerability` |
| VM-018 | Common Vulnerability Patterns | ranked_entity_analysis | CVE present on 8+ applications with 4+ open instances. | `application.has_vulnerability.vulnerability` |
| VM-019 | Systemic Remediation Gaps | ranked_entity_analysis | Overdue share 1 SD above the category mean, or remediation rate 1 SD below it. | `application.has_vulnerability.vulnerability` |
| VM-020 | Emerging Risk Clusters | ranked_entity_analysis | Six or more applications affected in 45 days and more than double the prior 90-day spread. | `application.has_vulnerability.vulnerability` |

### Security Operations (SOC)

| ID | Capability | Playbook | Detection criteria | Required relationships |
|---|---|---|---|---|
| SOC-001 | Incident Volume Trend | trend_deterioration_analysis | Recent weekly average at least 20% above baseline. | `security_incident.involves.asset` |
| SOC-002 | Incident Severity Distribution | distribution_shift_analysis | Critical or high share up by at least 4 percentage points. | `security_incident.involves.asset` |
| SOC-003 | Mean Time to Detect Analysis | trend_deterioration_analysis | Recent MTTD at least 15% above baseline. | `security_incident.contains.security_alert` |
| SOC-004 | Mean Time to Respond Analysis | trend_deterioration_analysis | Recent MTTR at least 20% above baseline. | `security_incident.contains.security_alert` |
| SOC-005 | Detection Rule Effectiveness | ranked_entity_analysis | At least 50 alerts and a false-positive rate of 60% or more. | `security_alert.triggered_by.detection_rule` |
| SOC-006 | False Positive Trend | trend_deterioration_analysis | Recent weekly false positives at least 30% above the rule's baseline, with at least 3 per week. | `security_alert.triggered_by.detection_rule` |
| SOC-007 | Recurring Incident Detection | ranked_entity_analysis | Active in 8+ weeks, at least 6 incidents in 45 days and 40% above baseline rate. | `security_incident.involves.asset` |
| SOC-008 | Threat Pattern Correlation | ranked_entity_analysis | Incident count at least 1.5 SD above other actors and at least 3 business units affected. | `security_incident.attributed_to.threat_actor`, `threat_actor.uses.ioc` |
| SOC-009 | Incident Escalation Analysis | ranked_entity_analysis | At least 10 recent incidents and escalation rate up 10+ percentage points. | `security_incident.involves.asset` |
| SOC-010 | High-Risk Asset Exposure | ranked_entity_analysis | Six or more incidents and at least 2.5 SD above the asset mean. | `security_incident.involves.asset`, `asset.corresponds_to.server` |

### Third-Party Risk (TPRM)

| ID | Capability | Playbook | Detection criteria | Required relationships |
|---|---|---|---|---|
| TPR-001 | Vendor Risk Trend | ranked_entity_analysis | Risk score up at least 10 points with a slope of at least 1 point per month. | `third_party.has_assessment.assessment` |
| TPR-002 | Critical Vendor Exposure | ranked_entity_analysis | At least one open critical finding and two open critical/high findings on a critical/high-tier vendor. | `third_party.has_finding.risk_finding` |
| TPR-003 | Overdue Assessment Actions | ranked_entity_analysis | Four or more overdue actions and at least 1 SD above the vendor mean. | `third_party.has_finding.risk_finding`, `risk_finding.remediated_by.remediation_action` |
| TPR-004 | Security Control Deficiencies | ranked_entity_analysis | Open findings at least 1 SD above the control mean. | `risk_finding.violates.security_control` |
| TPR-005 | Recurring Vendor Findings | ranked_entity_analysis | The same control failed in at least 2 assessments, in every assessment of the vendor, and is still open. | `third_party.has_assessment.assessment`, `assessment.identifies.risk_finding`, `risk_finding.violates.security_control` |
| TPR-006 | Vendor Risk Concentration | ranked_entity_analysis | At least 3 high-risk vendors and high-risk share 1 SD above other industries. | `third_party.has_contract.contract` |
| TPR-007 | Assessment Completion Trends | trend_deterioration_analysis | On-time completion at least 15% below baseline. | `third_party.has_assessment.assessment` |
| TPR-008 | Third-Party Remediation Effectiveness | ranked_entity_analysis | At least 4 findings and resolution rate of 25% or less. | `third_party.has_finding.risk_finding` |
| TPR-009 | Business Service Dependency Risk | ranked_entity_analysis | A critical business service supported by at least one vendor with risk score >= 65 and a maximum vendor risk of 70 or more. | `third_party.supports.business_service`, `application.supports.business_service` |
| TPR-010 | Emerging Third-Party Risk | ranked_entity_analysis | Risk up at least 6 points in a quarter and now at 55 or above. | `third_party.has_assessment.assessment` |
