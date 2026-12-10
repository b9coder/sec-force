# Actions Catalog

What can be done about each kind of record, and the outcomes that call for it. The agent proposes published actions on
the signals they match, naming the records each action targets, who owns it, the approval it needs and when it is due.
**Proposals only:** nothing is executed, ticketed or sent.

## Where it lives

* **Admin → Agent Intelligence Studio → Actions Catalog** (`/admin/studio/action`): a governed registry kind (`action`),
  like metrics and approved queries. Drafts are validated, tested, submitted, approved and published; agents use only the
  published version, and each proposal names the action's key and version.
* Sample actions ship with the domain packs: `admin/api/admin_api/domains/<domain>/studio.actions.yaml` (13 actions across
  vulnerability, SOC, third-party risk and IAM).

## Definition

```yaml
key: vm.emergency_patch_kev
name: Emergency patch of a vulnerability exploited in the wild
action_type: remediate        # remediate | mitigate | escalate | investigate | review | accept_risk | notify | improve_process
applies_to: vulnerability     # the ontology entity it acts on
when:
  capabilities: [VM-030]      # optional: only signals of these capabilities
  analytics_types: []         # optional: descriptive | diagnostic | predictive | prescriptive
  min_severity: medium        # optional
  condition: "kev_listed == 1"   # evaluated on each evidence record; the records that meet it are the targets
  min_matches: 1
exclude: "remediation_status == 'risk_accepted'"   # records that must never get the action
template: "Patch {cve_id} on '{application}' within {due_in_days} days ..."   # rendered per target record
rationale: Why the action fits the outcome.
owner_role: Application owner
approval: change_approval     # none | owner | change_approval | risk_owner | ciso
due_in_days: 7
effort: medium
max_targets: 5                # proposals listed per signal; the rest are counted
priority: 95                  # ranks actions on a signal (at most 3 per signal)
```

Conditions use the same safe expressions as playbooks (`analytics/expressions.py`): column names of the evidence
records, comparisons, `and`/`or`, arithmetic. A condition that names a column the signal's evidence does not have makes the
action not applicable to that signal, so KEV actions never attach to, say, a team-level SLA signal.

**Validate** checks the type, approval, capabilities, perspectives, severity and that the expressions parse. **Test**
runs the capabilities the action applies to (or the domain's top ones, or `capability_id`) with the draft and shows
which signals would get it and the rendered proposals.

## In answers

`run_capability` attaches `proposed_actions` to each matching signal (`agent/secforce_agent/analytics/actions.py`). The
signal card shows them under **Proposed actions** with type, owner, due date, approval and why; the summary lists the top
three after **Next step**. The capability's own recommended action is unchanged.
