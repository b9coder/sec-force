/* What each Admin portal field means and what to enter. Pages wrap their forms in
   <FieldHelpProvider help={HELP.x}>; every <Field> whose label appears here gets an info icon with this text. */
import type { FieldHelpMap } from "@shared/components/ui";

const common: FieldHelpMap = {
  Name: "The display name analysts and SMEs see. Keep it short and specific, e.g. \"Critical Application\".",
  Description: "One or two sentences on what this is and when it is used. Shown in lists and to reviewers.",
  Owner: "The person or team accountable for this item and its upkeep, e.g. \"Vulnerability Management SME team\".",
  Domain: "The security domain it belongs to (Vulnerability Management, SOC, IAM, TPRM). Leave as shared when it applies to all domains.",
  "Change note": "Why this version was created or changed. Reviewers read it before approving, and it is kept in the audit trail.",
};

const securityContext: FieldHelpMap = {
  ...common,
  Category:
    "What kind of knowledge this is: a security definition (meaning of a term), classification criteria (conditions that classify records), a risk and prioritization rule, interpretation guidance (how to read trends and signals), or a policy or exception.",
  Key: "A permanent, unique identifier in lower case with dots or underscores, e.g. vm.criteria.crown_jewel. Other definitions reference it; it cannot change later.",
  "Security domain": "The domain whose agents use this definition. Choose \"All domains\" only for knowledge that applies everywhere.",
  "SME owner": "The subject-matter expert or team accountable for the content. Approvers check with them before publishing.",
  Description: "A one-line summary of the definition, shown in lists and in the agent's citation.",
  "Applicable entity": "The ontology entity the definition is about or classifies (e.g. application, vulnerability). Conditions are evaluated on records of this entity.",
  "Related entities": "Other entities the definition looks at through ontology relationships, e.g. business_service for an application. Comma separated keys.",
  Definition: "The definition in plain language. The agent quotes it in answers, so write it as you want analysts to read it. Structured conditions, not this text, decide classifications.",
  Guidance: "How to interpret the pattern or signal, in plain language. The agent uses it to explain potential signals; it never turns guidance into a confirmed finding.",
  "Classification it establishes":
    "A machine label for the classification this definition creates, e.g. critical_application. Other definitions refer to it in their conditions. Leave empty if it does not classify anything.",
  "Classification term": "The human name of the classification shown to analysts, e.g. \"Critical Application\".",
  "Scope: also applies in domains": "Extra domain keys where the definition applies (e.g. soc). Leave empty to use only its own security domain.",
  Effect:
    "What applying the definition does: raise remediation priority, keep severity visible, flag a potential signal, exclude accepted items from backlog counts, recommend escalation, or define what a valid record requires. Leave empty for plain definitions and criteria.",
  "Priority points": "Points added to an application's ranking score when the rule's conditions are confirmed (1 to 30). Technical severity is never changed.",
  References: "Keys of other definitions this one builds on, e.g. vm.criteria.critical_application. The agent loads them together.",
  Keywords: "Words or phrases in a question that make this definition relevant, e.g. \"crown jewel, business critical\". Its name and entity are matched automatically.",
  Source: "Where the definition comes from: a policy or standard (with section), an SME workshop, or sample content.",
  "Effective from": "The first day agents may use the published definition. Leave empty to apply as soon as it is published.",
  "Effective to": "The last day agents use it. Leave empty for no end date. After this date it stays published but is not applied.",
  "Change note": "Why this version was created or changed. Approvers read it, and it is kept in the audit trail.",
  "Test question": "A question an analyst might ask. The test checks whether the agent would select this definition for it.",
  "Review note (sent with approve, reject and retire)": "A note recorded in the audit trail with your approve, reject or retire action, e.g. the reason for rejecting.",
};

const registry: FieldHelpMap = {
  ...common,
  Definition: "What the business term means in your organisation, in one or two sentences. The agent uses it to interpret questions that use the term.",
  Synonyms: "Other words and phrases analysts use for the same term, e.g. aged vulnerability, stale vulnerabilities. Each synonym may mean only one term; validation rejects clashes.",
  "Related metrics": "Metrics from the Metric Registry that measure this term, e.g. vulnerability_aging_days. The agent uses them when a question mentions the term.",
  "Related entities": "Ontology entities the term is about, e.g. vulnerability. They tell the agent which data to look at.",
  Context: "Extra guidance on how and where the term is used, e.g. thresholds or exceptions SMEs agree on.",
  "Example questions": "Questions analysts might ask that use the term, one per line. The test checks that each one is recognised as this term.",
  Key: "A permanent, unique identifier in lower case, e.g. patch_debt or vm.open_by_team. Other items and playbooks refer to it; it cannot change later.",
  "Definition (JSON)": "The item's full definition as JSON. The template shows the expected fields; Validate checks it before it can be submitted.",
  "Definition (read-only: create a new draft to change it)": "Published and reviewed versions cannot be edited. Create a new draft from the live version to change it.",
  "Test parameters (JSON)": "Inputs for the test run, as JSON, e.g. a dimension for a metric or parameters for a query. Tests never change what agents use.",
  "Review note (sent with approve / reject)": "A note recorded in the audit trail with your approve or reject action.",
  Output:
    "What the metric service should return: value (one number), breakdown (one value per dimension member), trend (one value per period) or raw (the records behind the metric, a page at a time). Empty runs the classic test with the published-version comparison. A metric definition can limit these with \"outputs\"; for an API or MCP metric, each output needs a mapping under source.outputs.",
  Dimension: "Breaks the result down by one of the metric's dimensions, e.g. team or severity. Required for the breakdown output.",
  Period: "The bucket size of the trend: day, week, month or quarter.",
  "Window (days)": "How far back to look, in days. Empty uses the metric's own time window.",
  Page: "Which page of raw records to return, starting at 1.",
  "Page size": "Records per page. Capped by the metric's raw.max_page_size.",
  "Sort by": "A raw column to order the records by. Rows with equal values are kept in a stable order across pages.",
  Direction: "Ascending or descending order for the sort column.",
};

const capability: FieldHelpMap = {
  ...common,
  Status: "Active capabilities are used by the agent; draft ones are being built; inactive ones are kept but never run.",
  Priority: "0 to 100. When several capabilities match a question, higher-priority ones are run first.",
  "Business objective": "The business question this capability answers, e.g. \"Find applications whose remediation is falling behind\".",
  "Required entities": "Ontology entity keys the analysis needs, e.g. application, vulnerability. The agent only runs it when these exist and are in scope.",
  "Required relationships": "Ontology relationship keys the analysis follows, e.g. application.has_vulnerability.",
  "Required attributes": "Attributes (entity.attribute) the analysis reads, e.g. vulnerability.severity. Used to check data availability.",
  Dimensions: "Ways the results can be broken down, e.g. owner, business_unit, severity.",
  Methodology: "How the analysis works, step by step, in plain language. Shown to analysts as the method behind a finding.",
  "Detection criteria": "When something counts as a finding, in plain language, e.g. \"backlog grew by more than 20% in 90 days\".",
  Playbook: "The ordered analysis steps this capability runs. Leave empty for capabilities run by built-in logic.",
  "Time windows (days)": "Lookback periods the analysis compares, e.g. 30, 90.",
  Keywords: "Words in a question that make the agent select this capability.",
  "Example questions": "Typical analyst questions this capability answers. Used to select it and in evaluation tests.",
  "Recommended actions": "Actions suggested to analysts when the capability produces a finding, one per line.",
  "Parameters (JSON)": "Configuration for the playbook steps as JSON: SQL, criteria, thresholds, templates and metric settings.",
};

const playbook: FieldHelpMap = {
  ...common,
  "Start from": "Start from an existing playbook as a template, or from an empty one.",
  Instructions: "The procedure in plain language. The steps implement it; reviewers compare the two.",
  "Default parameters": "Default parameter values as JSON. Each capability's own parameters override them.",
  "Step id": "A short, unique id for the step (letters, digits and underscores). Later steps refer to it in \"Depends on\".",
  Type: "What the step does: run SQL or an approved query, follow relationships, compute a metric or statistics, check a condition, validate data, run sandboxed Python, call the LLM, ask for approval, or build the output.",
  Query: "The SQL to run, or a reference such as $params.query. It must be read-only; bind parameters like :as_of and :ids are filled in at run time.",
  "Output dataset name": "Name under which this step's result is stored, so later steps can use it as their input.",
  "Extra bind params": "Additional SQL bind parameters as JSON, using references such as $values.flagged_ids.",
  Relationships: "Ontology relationship keys to follow. Leave empty to use the capability's required relationships.",
  "Row limit": "The maximum number of rows the step may return.",
  Function: "The built-in function the step runs, e.g. a statistic or the output builder.",
  "Input dataset": "The name of an earlier step's output to use as input.",
  Arguments: "Arguments for the function as JSON.",
  Expression: "A safe expression over computed values, e.g. flagged_count > 0. If it is false, the playbook follows \"If false\".",
  "If false": "What happens when the condition is false: stop without a finding, or continue with the next steps.",
  "Message when false": "The explanation recorded when the condition is false, e.g. \"No application exceeded the threshold\".",
  Rules: "Data quality checks as JSON, e.g. a minimum row count or completeness. The step fails when they are not met.",
  "Approved query key": "The key of a published query in the Query Registry.",
  Parameters: "Parameters for the approved query as JSON, e.g. {\"limit\": 20}. References such as $scope_ids are resolved at run time.",
  "Metric key": "The key of a published metric in the Metric Registry.",
  Dimension: "Optional breakdown for the metric, e.g. owner.",
  "Window (days)": "Lookback period for the metric in days. Leave empty to use the metric's own window.",
  "For the capability's subject": "Restrict the metric to the entities the question is about, instead of the whole estate.",
  "Input datasets": "Earlier step outputs passed to the Python code as pandas DataFrames.",
  "Python code": "Python run in the sandbox. It may use the listed libraries only, has no file, network or OS access, and must set its result.",
  "Reason shown to the analyst": "Why the playbook pauses for approval here. The analyst sees it before approving.",
  "Depends on": "Ids of earlier steps that must succeed first. If any fails or is skipped, this step is skipped.",
  "Run only when": "Optional safe expression; the step runs only when it is true, e.g. row_count > 0.",
  "Optional step": "When on, a failure of this step is recorded but does not stop the playbook.",
};

const ontologyEntity: FieldHelpMap = {
  Name: "The business name of the entity, e.g. \"Risk Exception\". Analysts use it in questions.",
  Key: "A permanent lower-case identifier, e.g. risk_exception. Derived from the name if left empty; it cannot change later.",
  "Primary domain": "The domain that owns this entity. Its analyses use it first.",
  "Secondary domains": "Other domains where the entity is also relevant, as comma-separated domain keys.",
  Description: "What the entity is, in one or two sentences.",
  "Business definition": "The agreed business meaning, e.g. \"An approved, time-bound acceptance of a vulnerability's risk\". The agent uses it to interpret questions.",
  Synonyms: "Other words analysts use for this entity, e.g. exception, waiver, accepted risk.",
  "Data provider": "Where the entity's records live. Only PostgreSQL is connected today.",
  "Source table": "The registered table that holds one row per record of this entity.",
  "Primary key": "The column that uniquely identifies each record.",
  "Display attribute": "The column shown as the record's name in answers, e.g. application_name.",
};

const ontologyRelationship: FieldHelpMap = {
  "Source entity": "The entity the relationship starts from, e.g. application.",
  "Relationship name": "A verb phrase in UPPER_SNAKE case, e.g. HAS_VULNERABILITY or HAS_EXCEPTION.",
  "Target entity": "The entity the relationship points to, e.g. vulnerability.",
  Cardinality: "How many target records one source record can have: one-to-one, one-to-many or many-to-many.",
  Domain: "The domain that owns the relationship. Cross-domain relationships connect entities of different domains.",
  Active: "Only active relationships are followed by the agent.",
  Description: "What the relationship means in business terms, e.g. \"A vulnerability covered by an approved risk exception\".",
  "Source key column": "The column in the implementation's result that holds the source entity's IDs.",
  "Target key column": "The column in the implementation's result that holds the target entity's IDs.",
  Provider: "The data platform the implementation runs on.",
};

const prompt: FieldHelpMap = {
  Title: "The prompt's name as analysts see it in Featured prompts and the Prompt Library.",
  "Prompt text": "Exactly what is sent to the agent. Use {{variable}} for inputs the analyst fills in.",
  "Short description": "One line telling analysts what the prompt answers.",
  Domain: "The domain the prompt belongs to; it is used to filter the Prompt Library.",
  Category: "A grouping for the library, e.g. Posture, Remediation, Exposure.",
  "Tags (comma separated)": "Search terms that help analysts find the prompt.",
  Icon: "The icon shown on the prompt's card.",
  "Suggested execution type": "A hint for reviewers about the kind of analysis expected. The agent still classifies every request itself.",
  "Default time window": "Optional analysis lookback, e.g. 90d, 12w, 6m, 1y.",
  "Related capabilities": "Optional Analytical Catalog capabilities this prompt is expected to use.",
  "Expected outcome": "What a good answer contains. Reviewers and evaluations compare answers with it.",
  "Visible to": "Who sees the prompt: everyone in the organization, or only the selected roles.",
  Owner: "The person or team accountable for the prompt.",
  Order: "Position among featured prompts; lower numbers appear first.",
  // prompt variables
  Name: "The variable's name, used as {{name}} in the prompt text. Letters, digits and underscores.",
  Label: "The question shown to the analyst when they fill in the variable.",
  Type: "The kind of input: free text, a number, or a choice from a list.",
  Default: "The value filled in when the analyst does not change it.",
  "Options (comma separated)": "The choices offered for a select variable.",
  "Help text": "Guidance shown under the input to explain what to enter.",
  // prompt management settings and analytics
  "Featured prompts shown": "How many featured prompts appear on a new conversation. The rest stay featured but are not displayed.",
  "Default tab for a new conversation": "Which tab analysts see first when they start a conversation.",
  From: "Start of the reporting period.",
  To: "End of the reporting period.",
};

const settings: FieldHelpMap = {
  "llm.provider": "Which language model provider the agent uses. \"auto\" picks the first one whose API key is configured.",
  "llm.model": "A specific model name for the provider. Leave blank to use the provider's default.",
  "llm.temperature": "How varied the model's wording is, from 0 to 1. Keep it low (around 0.1) for consistent analysis.",
  "llm.enable_hypotheses": "Let the model propose cross-domain hypotheses. They are always labelled as hypotheses to validate.",
  "llm.enable_sql_generation": "Let the model write SQL for questions no capability covers. Every query is validated as read-only first.",
  "limits.max_capabilities_per_run": "The most analytical capabilities one chat question may run.",
  "limits.max_complementary_per_run": "How many capabilities from other analytical perspectives (descriptive, diagnostic, predictive, prescriptive) a chat question may also run. Their outcomes are shown only when material and backed by evidence.",
  "limits.discovery_max_capabilities": "The most capabilities run by a discovery (scheduled or proactive) investigation.",
  "limits.discovery_top_n": "How many signals a discovery run reports.",
  "limits.max_queries_per_run": "The total number of queries one investigation may run before it stops.",
  "limits.max_rows_per_query": "The maximum rows any single query may return.",
  "limits.statement_timeout_ms": "How long one query may run, in milliseconds, before it is cancelled.",
  "limits.min_confidence": "Findings with confidence below this value (0 to 1) are not reported.",
  "agent.require_plan_approval": "When on, analysts approve the analysis plan before the agent runs it in chat.",
  "agent.cross_domain_discovery": "When on, the agent looks at related domains and proposes cross-domain hypotheses.",
  "agent.max_relationship_hops": "How many relationship steps the agent may follow between entities.",
  "email.mode": "dev keeps emails in the outbox and as .eml files; smtp sends them through the SMTP server below.",
  "email.smtp_host": "The SMTP server's host name.",
  "email.smtp_port": "The SMTP server's port, e.g. 587 for TLS or 1025 for a local test server.",
  "email.smtp_use_tls": "Use TLS when connecting to the SMTP server.",
  "email.smtp_username": "The SMTP login name. The password comes from the SMTP_PASSWORD environment variable.",
  "email.from_address": "The sender shown on emails, e.g. SecForce Intelligence <intel@example.com>.",
  "email.app_base_url": "The analyst workspace address used for links in emails.",
  "scheduler.enabled": "Run scheduled jobs in the background.",
  "scheduler.default_timezone": "Time zone for new schedules, e.g. UTC or Europe/London.",
  "scheduler.misfire_grace_seconds": "How late a job may still start after a missed run time (for example after a restart).",
  "preferences.display_name": "The name shown for the workspace user.",
  "preferences.default_domain": "The domain new conversations start in.",
  "preferences.theme": "The colour theme.",
};

const knowledgeManager: FieldHelpMap = {
  Name: "The name of the proposed definition, as SMEs and analysts will see it once published.",
  Description: "A short summary of the proposed change: what it defines and why.",
  "Specification (follows the registry's schema for this kind)":
    "The proposed item as JSON, in the same format as its registry (for example a security context definition or a glossary term). Edit it before submitting; it is validated again and still needs approval before agents use it.",
};

export const HELP = { knowledgeManager, securityContext, registry, capability, playbook, ontologyEntity, ontologyRelationship, prompt, settings };
