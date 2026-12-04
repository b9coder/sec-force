import { BookText, ClipboardCheck, Database, FileJson, FlaskConical, Gauge, GitBranch, Network, ScrollText, ShieldCheck, Sigma, TerminalSquare, Workflow, type LucideIcon } from "lucide-react";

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
    kind: "output_schema", label: "Output schema", plural: "Output & Evidence Schemas", icon: FileJson,
    description: "The structure every answer type must follow: severity, confidence and completeness kept apart; findings, signals and hypotheses distinguished.",
    columns: [{ key: "type", label: "Type" }],
    template: { type: "custom", fields: [{ name: "title", type: "string", required: true }], example: { title: "Example" } },
    testHint: "Validates the example payload against the fields.",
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
export const STUDIO_SECTIONS: { to: string; label: string; icon: LucideIcon; description: string; kind?: string }[] = [
  { to: "/admin/ontology", label: "Ontology Studio", icon: Network, description: "Entities, attributes, sensitivity, source systems and relationships with business meaning and validation rules." },
  { to: "/admin/studio/glossary_term", label: "Business Glossary", icon: BookText, kind: "glossary_term", description: KIND_MAP.glossary_term.description },
  { to: "/admin/studio/metric", label: "Metric Registry", icon: Sigma, kind: "metric", description: KIND_MAP.metric.description },
  { to: "/admin/catalog", label: "Analytical Intelligence Catalog", icon: Gauge, description: "Capabilities with category, metrics, evidence and validation requirements, follow-ups and output schema." },
  { to: "/admin/playbooks", label: "Playbook Studio", icon: Workflow, description: "Ordered, conditional steps: SQL, approved queries, metrics, relationships, sandboxed Python, LLM, validation and approvals." },
  { to: "/admin/studio/query_template", label: "Data Source & Query Registry", icon: Database, kind: "query_template", description: "Approved parameterised queries and the data sources behind them." },
  { to: "/admin/studio/policy", label: "Agent Policies", icon: ShieldCheck, kind: "policy", description: KIND_MAP.policy.description },
  { to: "/admin/studio/output_schema", label: "Output Schema Registry", icon: FileJson, kind: "output_schema", description: KIND_MAP.output_schema.description },
  { to: "/admin/evaluation", label: "Evaluation & Testing", icon: ClipboardCheck, description: "Regression runs over evaluation cases, latency and cost, failures and human feedback." },
  { to: "/admin/governance", label: "Versioning & Governance", icon: GitBranch, description: "Review queue, approvals, audit trail, capability gaps and agent observations." },
];

export const GOVERNANCE_ICON = ScrollText;
