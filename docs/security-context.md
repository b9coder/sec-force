# Security Context Management

Security Context Management lets InfoSec SMEs manage the knowledge that agents use to interpret security data:

- what a term means,
- how entities are classified,
- what raises remediation priority,
- how to read a trend,
- which policies and exceptions apply.

Agents use only approved and published definitions that are in effect today. Each answer cites the definitions it used, by name and version.

## Model

Every definition is a Studio registry item of kind `security_context` (`studio_artifacts`). It therefore inherits:

- versioning,
- the audit trail,
- four-eyes approval,
- the role checks (SMEs and admins author; approvers and admins approve, publish, retire and restore).

| Field | Where |
|---|---|
| Name, description, security domain, SME owner, change note | artifact columns |
| Version, approval status, approved by and at, published at | artifact columns |
| Effective from / to, retired at / by | artifact columns (migration `e7f1a2b3c4d5`) |
| Category, definition or guidance, applicable entity and related entities, scope, classification label and term, structured conditions, effect, keywords, references, source, sample flag | `spec` |

The lifecycle is draft → in review → approved → published. A published version later becomes superseded, when a newer version is published, or retired.

A retired or superseded version can be restored. It goes back to approved and is published again. Rejected drafts can be edited and resubmitted.

The five categories (`shared/python/secforce_shared/security_context.py`) are:

- Security Definitions
- Classification Criteria
- Risk and Prioritization Rules
- Security Interpretation Guidance
- Policies and Exceptions

Domains are not hard-coded. A definition belongs to a domain such as vulnerability, SOC, IAM or TPRM, and can widen its reach with `scope.domains`. Packs add definitions in `admin/api/admin_api/domains/<domain>/security_context.yaml`.

### Structured conditions

Conditions form a tree of `any` / `all` groups. Each rule in a group is one of these kinds:

- **Attribute:** an attribute of the record, or of a related record through an ontology relationship.
- **Classification:** another definition's classification of the same record or a related one.
- **Metric:** a per-application metric compared with a value or an estate statistic (`estate_median`, `estate_p75`, `estate_p90`), or a count of classified records.
- **Estate:** an estate measure, such as the share of a count held by the top N applications.

Conditions are evaluated with three-valued logic: true, false and not determined.

- If an attribute the ontology does not have, the rule is **unavailable**. The agent reports it as missing data and never assumes a value.
- If a record's value is null, the rule is not determined for that record.
- An `any` group can still be true from the rules that can be checked. When it relies on those alone, it is marked partial.

Effects:

| Effect | What it does |
|---|---|
| `elevate_priority` | Adds points to the ranking score. Technical severity is never changed. |
| `preserve_severity` | A guardrail stated in the answer. |
| `flag` | Marks a potential signal. |
| `exclude_from_backlog` | Excludes accepted vulnerabilities from overdue and aged counts, but only when a valid exception can be shown. |
| `escalate` | Recommends escalation. |
| `require` | Defines what a valid record must have. |

## Sample content

The Vulnerability Management pack installs 18 illustrative definitions and the SOC pack installs one. They cover:

- the definitions Critical Vulnerability, Critical Application, Internet-Facing Application, Overdue Vulnerability and Aged Vulnerability;
- the classification criteria, risk rules, interpretation guidance and policies.

They are installed as **in review, sample, pending SME approval**, so agents do not use them until an approver publishes each one. Reloading the packs never overwrites a definition an SME has touched.

Some sample criteria use attributes the sample data does not have: known exploitation, exploitability scores, a security designation, and exception owners. Risk exceptions are not mapped in the ontology either. These gaps are kept on purpose, to show how missing data is reported rather than assumed.

## How agents use it

1. **Retrieve.** The `resolve_security_context` graph node runs before `explore` (rankings, profiles, comparisons) and after relationship discovery (analytical questions).
   - It loads only published, effective definitions through the metadata API.
   - It selects the ones relevant to the question by domain, entities, wording and intent (`agent/secforce_agent/context/retrieval.py`), at most 20.
   - It adds the definitions those depend on.
   - Nothing else from the registry reaches the analysis or a prompt, and no definition is written into agent instructions.
2. **Apply** (`agent/secforce_agent/context/apply.py`, `evaluate.py`):
   - Classify the applications in the answer.
   - Raise rank scores with confirmed priority rules.
   - Exclude backlog only where a valid exception can be shown.
   - Evaluate guidance as potential signals.
   - Collect missing data.
3. **Cite.** The answer's `security_context` block lists each definition with its name, version, category, why it was selected, and its status:
   - applied
   - partially applied
   - not evaluable
   - considered

   The block also lists confirmed facts, potential signals and missing data. Ranked rows carry `context`: their classifications with the basis, priority points, and potential signals. The narrative names the definitions and versions it used, and says when they are sample content.

## Admin portal

`/admin/security-context` has:

- counts: definitions, in use by agents, pending approval, sample;
- category tabs, filters for domain, status and search;
- a preview of which published definitions the agent would retrieve for a question.

Each definition page has:

- a structured editor: fields, a condition builder with ontology attributes, effect, keywords, source, effective dates and the sample flag;
- a JSON view;
- validation, which checks attributes against the ontology and references against other definitions;
- a test on the data, with counts, missing data, matches and a retrieval check;
- the lifecycle actions;
- versions with diffs, and the audit trail.

## API

Generic registry endpoints under `/api/studio/security_context/...`:

- create, update, validate, test, submit, approve, reject, publish;
- `retire`, `draft`, `restore`, `diff`.

Module endpoints:

| Method | Path | Summary |
|---|---|---|
| GET | `/api/studio/context/meta` | Categories, operators, effects, metric references, entities with attributes and related entities, classification labels, domains |
| GET | `/api/studio/context/overview` | Counts by category and status, in use by agents, pending approval, samples |
| POST | `/api/studio/context/preview` | `{question, domains?}` → the published definitions the agent would select, and why |
| POST | `/v1/context/evaluate` (agent, internal) | Evaluate one definition version on the data (the Studio test) |
| POST | `/v1/context/retrieve` (agent, internal) | Retrieval preview |

## Tests

`agent/tests/test_security_context.py` covers:

- samples pending and unused;
- the full lifecycle through the API, including role checks, immutability, diff, retire, restore and audit;
- effective windows;
- structural validation;
- retrieval scoping;
- three-valued classification and missing data;
- that unknown values are never assumed;
- the example ranking question with citations;
- unchanged answers without published context;
- that only published versions reach the agent;
- analytical answers.

The web tests are `shared/web/src/__tests__/SecurityContext.test.tsx` and `admin/web/src/__tests__/SecurityContext.test.tsx`.
