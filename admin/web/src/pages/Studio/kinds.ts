import { BookMarked, BookText, ClipboardCheck, ClipboardList, Database, FileJson, FlaskConical, Gauge, GitBranch, Network, ScrollText, ShieldCheck, Sigma, TerminalSquare, Workflow, type LucideIcon } from "lucide-react";

export interface KindMeta {
  kind: string;
  label: string;
  plural: string;
  icon: LucideIcon;
  description: string;
  /** spec fields shown as columns in the list */
  columns?: { key: string; label: string }[];
  template: Record<string, any>;
  testHint?: string;
  testParams?: Record<string, any>;
}

export const KINDS: KindMeta[] = [
  {
    kind: "glossary_term", label: "Glossary term", plural: "Business Glossary", icon: BookText,
    description: "Business terms, synonyms and definitions. The agent maps the words analysts use onto these definitions instead of guessing.",
    columns: [{ key: "definition", label: "Definition" }],
    template: { definition: "", synonyms: [], context: "", related_metrics: [], related_entities: [], examples: [] },
    testHint: "Checks that every example question is recognised as this term.",
  },
  {
    kind: "metric", label: "Metric", plural: "Metric Registry", icon: Sigma,
    description: "Versioned, testable metric definitions (calculation, time window, dimensions, filters). Agents must use the published definition.",
    columns: [{ key: "definition", label: "Definition" }, { key: "unit", label: "Unit" }],
    template: {
      definition: "", methodology: "", unit: "count", format: "int", higher_is_better: false, aggregation: "count",
      required_entities: [], time_window_days: 90, time_column: "v.detected_at",
      from: "secdata.vulnerabilities v JOIN secdata.applications a ON a.application_id = v.application_id",
      where: "", value: "COUNT(*)", min_sample: 3, subject_column: "a.application_id",
      dimensions: { criticality: { label: "Application criticality", select: "a.criticality" } }, filters: { severity: "v.severity" },
      validation_rules: [{ check: "min_rows", value: 1 }],
    },
    testHint: "Computes the metric on the sample data and compares it with the published version.",
    testParams: { dimension: "criticality" },
  },
  {
    kind: "query_template", label: "Approved query", plural: "Query Registry", icon: TerminalSquare,
    description: "Parameterised, read-only SQL the agent may run for retrieval questions, with limits, validation and intent patterns.",
    columns: [{ key: "max_rows", label: "Max rows" }],
    template: { sql: "SELECT ... FROM secdata.... WHERE ... LIMIT :limit", parameters: [{ name: "limit", type: "int", default: 20, min: 1, max: 100 }], max_rows: 100,
      entities: [], output_schema: "data_table", intent: { patterns: [], keywords: [] } },
    testHint: "Runs the query read-only with its default parameters.",
    testParams: { params: {} },
  },
  {
    kind: "data_source", label: "Data source", plural: "Data Sources", icon: Database,
    description: "Where analytical data comes from: provider, schema, read-only role, tables, freshness and quality rules. Never stores secrets.",
    columns: [{ key: "provider", label: "Provider" }, { key: "freshness_sla_hours", label: "Freshness SLA (h)" }],
    template: { provider: "postgres", schema: "secdata", connection: { env: "ANALYTICS_DATABASE_URL", read_only: true }, freshness_sla_hours: 24, tables: [], quality_rules: [] },
    testHint: "Checks the tables exist and how fresh the data is.",
  },
  {
    kind: "policy", label: "Agent policy", plural: "Agent Policies", icon: ShieldCheck,
    description: "Platform, domain, capability and role guardrails. Lower levels can only tighten; the LLM cannot override them.",
    columns: [{ key: "scope", label: "Scope" }, { key: "target", label: "Target" }],
    template: { scope: "domain", target: "vulnerability", rules: { max_rows: 2000, allow_adhoc_sql: true, require_approval_for: [] } },
    testHint: "Shows the effective policy before and after this version.",
    testParams: { role: "analyst" },
  },
  {
    kind: "output_schema", label: "Output schema", plural: "Output Schemas", icon: FileJson,
    description: "The structure every answer type must follow: severity, confidence and completeness kept apart; findings, signals and hypotheses distinguished.",
    columns: [{ key: "type", label: "Type" }],
    template: { type: "custom", fields: [{ name: "title", type: "string", required: true }], example: { title: "Example" } },
    testHint: "Validates the example payload against the fields.",
  },
  {
    kind: "security_context", label: "Security context definition", plural: "Security Context Management", icon: BookMarked,
    description: "SME-managed security definitions, classification criteria, risk rules, interpretation guidance and policies.",
    columns: [{ key: "category", label: "Category" }],
    template: { category: "security_definition", definition: "", applies_to: { entity: "" }, keywords: [] },
    testHint: "Evaluates the definition on the data and checks whether the agent would select it for a question.",
    testParams: { question: "", limit: 10 },
  },
  {
    kind: "action", label: "Action", plural: "Actions Catalog", icon: ClipboardList,
    description: "What can be done about each kind of record and the outcomes that call for it. The agent proposes published actions on matching signals, with the records they target, who owns them and the approval needed. Proposals only: nothing is executed.",
    columns: [{ key: "action_type", label: "Type" }, { key: "owner_role", label: "Owner" }, { key: "due_in_days", label: "Due (days)" }],
    template: {
      action_type: "remediate", applies_to: "vulnerability",
      when: { capabilities: [], analytics_types: [], min_severity: "medium", condition: "kev_listed == 1", min_matches: 1 },
      exclude: "remediation_status == 'risk_accepted'",
      template: "Patch {cve_id} on '{application}' within {due_in_days} days",
      rationale: "", owner_role: "Application owner", approval: "change_approval", due_in_days: 7, effort: "medium", max_targets: 5, priority: 70,
    },
    testHint: "Runs the capabilities it applies to (or the domain's top ones) with this version and shows the actions it would propose.",
    testParams: { capability_id: "" },
  },
  {
    kind: "eval_case", label: "Evaluation case", plural: "Evaluation Cases", icon: FlaskConical,
    description: "Questions with expected agent behaviour, used for regression testing before and after changes.",
    columns: [{ key: "question", label: "Question" }],
    template: { question: "", expected: { category: "retrieval", status: "completed" } },
    testHint: "Runs the question through the agent and scores the behaviour.",
  },
  {
    kind: "capability_revision", label: "Capability revision", plural: "Capability Revisions", icon: Gauge,
    description: "Proposed changes to analytical capabilities. Publishing applies them to the live catalog.",
    columns: [{ key: "category", label: "Category" }, { key: "playbook_key", label: "Playbook" }],
    template: {},
    testHint: "Runs the capability with this revision's definition.",
  },
  {
    kind: "playbook_revision", label: "Playbook revision", plural: "Playbook Revisions", icon: Workflow,
    description: "Proposed changes to playbooks. Publishing makes them live for every capability that uses the playbook.",
    template: {},
    testHint: "Runs a capability that uses this playbook with the revised steps.",
  },
];

export const KIND_MAP: Record<string, KindMeta> = Object.fromEntries(KINDS.map((k) => [k.kind, k]));

/** The ten sections of the Agent Intelligence Studio. */

export const GOVERNANCE_ICON = ScrollText;
