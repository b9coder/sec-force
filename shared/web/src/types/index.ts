export type Severity = "critical" | "high" | "medium" | "low";
export type Classification = "confirmed" | "potential" | "hypothesis";

export interface Domain {
  key: string;
  name: string;
  description: string;
  color: string;
  icon: string;
  keywords: string[];
  enabled: boolean;
  entity_count: number;
  capability_count: number;
}

export interface Attribute {
  id?: number;
  name: string;
  column_name: string;
  data_type: string;
  description: string;
  synonyms: string[];
  is_important: boolean;
  is_primary_key?: boolean;
}

export interface Entity {
  id: number;
  key: string;
  name: string;
  domain: string;
  secondary_domains: string[];
  description: string;
  business_definition: string;
  synonyms: string[];
  provider: string;
  source_table: string;
  primary_key: string;
  display_attribute: string | null;
  is_custom: boolean;
  attributes: Attribute[];
  relationships?: Relationship[];
  capabilities?: { id: string; name: string; domain: string }[];
  updated_at?: string;
}

export interface Implementation {
  id?: number;
  provider: string;
  implementation_type?: string;
  query_template: string;
  source_key: string;
  target_key: string;
  join_keys: { source: string; target: string }[];
  version?: number;
  active?: boolean;
}

export interface Relationship {
  id: number;
  key: string;
  name: string;
  source_entity: string;
  target_entity: string;
  description: string;
  cardinality: string;
  domain: string;
  active: boolean;
  is_custom: boolean;
  implementation: Implementation | null;
  implementations: Implementation[];
}

export interface GraphData {
  nodes: { id: string; name: string; domain: string; secondary_domains: string[]; table: string; attributes: number; is_custom: boolean }[];
  edges: { id: string; key: string; source: string; target: string; name: string; domain: string; cardinality: string; active: boolean; has_implementation: boolean; is_custom: boolean }[];
}

export interface MetricCfg {
  column: string;
  label: string;
  format?: string;
  aggregate?: string;
}

export type AnalyticsType = "descriptive" | "diagnostic" | "predictive" | "prescriptive";
export const ANALYTICS_TYPES: AnalyticsType[] = ["descriptive", "diagnostic", "predictive", "prescriptive"];

export interface HistoryRequirements {
  min_history_days?: number;
  granularity?: string;
  windows?: number[];
  note?: string;
}

export interface Capability {
  id: string;
  name: string;
  domain: string;
  description: string;
  business_objective: string;
  required_entities: string[];
  required_relationships: string[];
  required_attributes: string[];
  methodology: string;
  time_windows: number[];
  dimensions: string[];
  detection_criteria: string;
  playbook_key: string | null;
  parameters: Record<string, any>;
  expected_output: Record<string, any>;
  recommended_actions: string[];
  keywords: string[];
  example_questions: string[];
  priority: number;
  status: "draft" | "active" | "inactive";
  version: number;
  default_severity?: string;
  last_test_status?: string | null;
  last_test_at?: string | null;
  last_test_summary?: string | null;
  readiness?: string[];
  playbook?: Playbook | null;
  versions?: { version: number; change_note: string; created_at: string }[];
  // agent intelligence
  category?: string | null;
  required_metrics?: string[];
  python_requirements?: Record<string, any>;
  evidence_requirements?: string[];
  validation_criteria?: string[];
  follow_ups?: string[];
  output_schema?: string | null;
  owner?: string;
  approval_status?: string;
  // analytical perspective
  analytics_type?: AnalyticsType;
  analytics_perspectives?: AnalyticsType[];
  business_questions?: string[];
  history_requirements?: HistoryRequirements;
  limitations?: string[];
  confidence_requirements?: string[];
}

export interface PlaybookStep {
  id: string;
  type: string;
  name?: string;
  description?: string;
  query?: string;
  function?: string;
  input?: string;
  output?: string;
  args?: Record<string, any>;
  params?: Record<string, any>;
  expression?: string;
  else?: string;
  message?: string;
  when?: string;
  optional?: boolean;
  relationships?: string[];
  rules?: Record<string, any>;
  limit?: number;
  query_key?: string;
  metric_key?: string;
  dimension?: string;
  window_days?: number;
  subject?: boolean;
  inputs?: string[];
  code?: string;
  reason?: string;
  depends_on?: string[];
}

export interface Playbook {
  key: string;
  name: string;
  domain: string;
  description: string;
  instructions: string;
  steps: PlaybookStep[];
  parameters: Record<string, any>;
  version: number;
  is_template: boolean;
  used_by?: { id: string; name: string }[];
  owner?: string;
  status?: string;
  versions?: { version: number; change_note: string; created_by: string; created_at: string | null }[];
  revisions?: StudioItem[];
}

/* ---------------------------------------------------------------- Agent Intelligence Studio */
export type StudioStatus = "draft" | "in_review" | "approved" | "published" | "superseded" | "inactive" | "rejected" | "retired";

export interface StudioItem {
  id: number;
  kind: string;
  key: string;
  version: number;
  name: string;
  domain: string | null;
  description: string;
  spec: Record<string, any>;
  status: StudioStatus;
  owner: string;
  created_by: string;
  change_note: string;
  validation: { ok?: boolean; errors?: string[]; warnings?: string[]; details?: any; at?: string };
  last_test: { ok?: boolean; summary?: string; output?: any; comparison?: any; at?: string };
  approved_by: string | null;
  approved_at: string | null;
  published_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  published_version?: number | null;
  label?: string;
  effective_from?: string | null;
  effective_to?: string | null;
  retired_at?: string | null;
  retired_by?: string | null;
  changes?: { field: string; before: any; after: any }[];
}

export interface AuditEntry {
  id: number;
  at: string;
  actor: string;
  role: string;
  action: string;
  kind: string;
  key: string;
  version: number | null;
  investigation_id: string | null;
  details: Record<string, any>;
}

export interface StudioDetail {
  kind: string;
  key: string;
  label: string;
  published: StudioItem | null;
  latest: StudioItem;
  versions: StudioItem[];
  dependencies: { uses: Record<string, any>; used_by: Record<string, any> };
  audit: AuditEntry[];
}

export interface PlanStepRec {
  id: number;
  seq: number;
  step_id: string;
  kind: string;
  title: string;
  ref: Record<string, any>;
  depends_on: string[];
  condition: string | null;
  status: string;
  attempts: number;
  output: Record<string, any>;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number;
}

export interface AnalysisPlan {
  id: string;
  investigation_id: string | null;
  parent_id: string | null;
  revision: number;
  question: string;
  category: string;
  complexity: string;
  status: string;
  objective: string;
  spec: Record<string, any>;
  versions: Record<string, any>;
  policy: Record<string, any>;
  requires_approval: boolean;
  approved_by: string | null;
  history: { at: string; from: string | null; to: string; actor: string; note: string }[];
  lineage: Record<string, any>;
  created_at: string | null;
  updated_at: string | null;
  steps?: PlanStepRec[];
  step_counts?: Record<string, number>;
  revisions?: AnalysisPlan[];
  investigation?: { id: string; status: string; question: string } | null;
}

export interface AnalysisSummary {
  category: string;
  subtype?: string | null;
  complexity: string;
  reasons: string[];
  plan_id: string | null;
  plan_status: string | null;
  terms: { name: string; version: number; matched: string; definition: string }[];
  metrics: { key: string; name: string; version: number }[];
  views: any[];
  diagnosis: any;
  report: any;
  gap: { id: number; missing: Record<string, any>; occurrences: number } | null;
  versions: Record<string, any>;
  output_conformance: { item: string; schema: string; version: number | null; ok: boolean; issues: string[] }[];
  query?: string | null;
  dimension?: string | null;
  retrieval_rows?: number | null;
  requires_approval?: boolean;
  output_schemas?: string[];
  python_used: boolean;
  policy: Record<string, any>;
  security_context?: SecurityContextBlock | null;
}

/* ---------------------------------------------------------------- security context (SME-managed InfoSec knowledge) */
export type ContextCategory = "security_definition" | "classification_criteria" | "risk_prioritization" | "interpretation_guidance" | "policy_exception";
export interface SecurityContextUse {
  key: string;
  name: string;
  version: number;
  category: ContextCategory | string;
  category_label: string;
  domain: string | null;
  entity: string | null;
  classification: string | null;
  definition: string;
  conditions_text: string | null;
  effect: string | null;
  sample: boolean;
  source?: string | null;
  owner?: string;
  effective_from?: string | null;
  effective_to?: string | null;
  why_selected: string[];
  used_for: string[];
  status: "applied" | "partially_applied" | "not_evaluable" | "referenced";
  notes: string[];
}
export interface SecurityContextBlock {
  items: SecurityContextUse[];
  missing_data: { what: string; needed_by: string[] }[];
  facts: { text: string; source: string }[];
  signals: { text: string; source: string; kind?: string }[];
  as_of?: string;
  samples_in_use?: number;
}
export interface ContextClassification { label: string; term: string; value: "yes" | "no" | "not determined"; basis: string[]; partial: boolean; source: string; key: string }
export interface RowContext {
  classifications: ContextClassification[];
  records: { label: string; term: string; count: number; source: string }[];
  signals: { key: string; name: string; version: number; kind: string; text: string; guidance: string }[];
  potential_priority: { key: string; name: string; version: number; count: number; text: string }[];
}
export interface ContextAdjustment { key: string; name: string; version: number; points: number; count: number; text: string }

export interface EvalCheck {
  check: string;
  passed: boolean;
  expected: any;
  actual: any;
  observation?: string | null;
}

export interface EvalRunRec {
  id: string;
  label: string;
  case_keys: string[];
  status: string;
  summary: { cases?: number; passed?: number; pass_rate?: number | null; latency_ms?: { mean: number; p50: number; max: number }; queries?: number; llm_calls?: number; failed_checks?: number };
  started_at: string | null;
  finished_at: string | null;
  results?: { case_key: string; case_version: number; investigation_id: string | null; passed: boolean; checks: EvalCheck[]; latency_ms: number; query_count: number; llm_calls: number; error: string | null }[];
}

export interface TrendPoint {
  period: string;
  value: number | null;
  baseline?: number | null;
  [k: string]: any;
}

export interface Insight {
  id?: string;
  investigation_id?: string;
  capability_id: string | null;
  capability_name: string;
  domain: string;
  domain_name?: string;
  title: string;
  summary: string;
  severity: Severity;
  entity_type?: string;
  affected_entities: { type: string; id: string | null; name: string; metrics: Record<string, any> }[];
  affected_count?: number;
  metrics: { label: string; value: any; format?: string; baseline?: any; baseline_label?: string }[];
  trend?: { points: TrendPoint[]; label: string; direction: string; change_pct?: number; deterioration_pct?: number; slope?: number; recent_mean?: number; baseline_mean?: number; series_keys?: string[] } | null;
  evidence: { columns: string[]; rows: Record<string, any>[]; row_count: number; population?: number; calculations: string[] };
  recommended_action: string;
  time_period?: { start: string; end: string; lookback_days: number };
  methodology: string;
  detection_criteria?: string;
  scores: Record<string, number>;
  priority: number;
  confidence: number;
  confidence_label: string;
  classification: Classification;
  hypotheses: string[];
  relationships: { key: string; name: string; source: string; target: string; rows_resolved?: number }[];
  sql: { purpose: string; sql: string; tables: string[]; rows?: number; duration_ms?: number; status?: string; params?: Record<string, any> }[];
  data_sources: string[];
  how_discovered: string;
  baseline_comparison?: string;
  playbook?: { key: string; name: string; steps: { name: string; type: string; status: string }[] };
  cross_domain?: boolean;
  related_domains?: string[];
  rank?: number;
  as_of?: string;
  created_at?: string;
  feedback?: { rating: string; comment: string; created_at: string }[];
  entity_key?: string;
  parent_signal?: { id: string; title: string } | null;
  analytics_type?: AnalyticsType;
  analytics_perspectives?: AnalyticsType[];
  complementary?: boolean;
  confidence_basis?: string;
  prediction?: Prediction;
  recommendation?: Recommendation;
  threat_intel?: ThreatIntel;
  proposed_actions?: ProposedAction[];
}

/** A published Actions Catalog entry proposed for this signal's outcome (a proposal only: nothing is executed). */
export interface ProposedAction {
  key: string;
  version?: number;
  name: string;
  type: string;
  applies_to?: string | null;
  proposals: string[];
  more: number;
  targets: number;
  why: string;
  rationale?: string;
  owner_role?: string | null;
  approval?: string;
  due_in_days?: number | null;
  effort?: string | null;
  reversible?: boolean;
}

/** A threat-intelligence feed: where it comes from, its version and when it was read. */
export interface ThreatIntelSource {
  source: "cisa_kev" | "first_epss" | "nvd" | string;
  name: string;
  url: string;
  catalog_version?: string | null;
  released_at?: string | null;
  fetched_at?: string | null;
  record_count?: number | null;
  mode: "live" | "snapshot" | string;
  note?: string | null;
}

export type MappingStatus = "mapped" | "product_mismatch" | "version_not_affected" | "version_unverified" | "unmapped_component" | "no_intel";

export interface EpssTrend {
  direction: "rising" | "falling" | "stable" | "unknown";
  latest: number;
  latest_date: string;
  delta?: number | null;
  prior_30d?: { date: string; epss: number } | null;
  prior_90d?: { date: string; epss: number } | null;
  points: { date: string; epss: number }[];
}

export interface ThreatIntelCve {
  cve_id: string;
  title?: string;
  component: string;
  vendor?: string | null;
  product?: string | null;
  installed_version?: string | null;
  affected_versions?: string | null;
  mapping_status: MappingStatus;
  mapping_label?: string;
  mapping_reason?: string | null;
  enriched: boolean;
  severity?: string;
  cvss_score?: number | null;
  nvd_url: string;
  open_vulnerabilities: number;
  applications: string[];
  servers: string[];
  application_count: number;
  server_count: number;
  overdue: number;
  max_age_days: number;
  internet_facing: number;
  critical_applications: number;
  kev?: { listed: boolean; date_added?: string | null; due_date?: string | null; ransomware: boolean; ransomware_use?: string | null;
    vendor_project?: string | null; product?: string | null; name?: string | null; required_action?: string | null; description?: string | null;
    catalog_version?: string | null; url: string };
  kev_statement?: string;
  epss?: { epss: number; percentile: number; date: string; tier: "high" | "elevated" | "low"; trend?: EpssTrend | null; url: string };
  epss_statement?: string;
  threat_weight?: number;
  threat_why?: string[];
  note?: string;
}

export interface ThreatIntelVulnerability {
  vulnerability_id: string;
  cve_id: string;
  component: string;
  product?: string | null;
  installed_version?: string | null;
  severity?: string;
  cvss_score?: number | null;
  application_id?: string;
  application?: string;
  criticality?: string;
  internet_facing?: boolean;
  server_id?: string | null;
  hostname?: string | null;
  team?: string | null;
  age_days: number;
  sla_due_at?: string | null;
  is_overdue: boolean;
  mapping_status: MappingStatus;
  kev_listed: boolean;
  kev_ransomware: boolean;
  epss?: number | null;
  epss_percentile?: number | null;
  epss_trend?: string | null;
}

/** CISA KEV and FIRST EPSS evidence behind a signal and how it changed the signal's priority. Not a signal of its own. */
export type IntelFreshnessState = "current" | "stale" | "failed" | "disabled" | "unavailable";

export interface IntelFreshness {
  source: string;
  label: string;
  state: IntelFreshnessState;
  fetched_at: string | null;
  age_hours: number | null;
  stale_after_hours: number;
  status?: string | null;
  last_error?: string | null;
  mode?: string | null;
}

export interface ThreatIntel {
  scope: string;
  sources: ThreatIntelSource[];
  freshness?: Record<string, IntelFreshness>;
  limitations?: string[];
  summary: {
    open_vulnerabilities: number;
    cves: number;
    enriched_vulnerabilities: number;
    enriched_cves: number;
    kev: { vulnerabilities: number; cves: string[]; ransomware_cves: string[]; internet_facing: number; critical_applications: number; overdue: number };
    epss_high: { vulnerabilities: number; cves: string[] };
    epss_elevated: { vulnerabilities: number; cves: string[] };
    epss_rising_cves: string[];
    not_enriched: Partial<Record<MappingStatus, number>>;
    no_intel_vulnerabilities: number;
  };
  priority: { before: number; after: number; uplift: number; points: number; capped: boolean; rule: string;
    reasons: { factor: string; points: number; findings: number; reason: string }[] };
  statement: string;
  recommended_action?: string | null;
  interpretation: { kev: string; epss: string };
  cves: ThreatIntelCve[];
  entities: { id: string; name: string; open_vulnerabilities: number; kev_vulnerabilities: number; high_epss_vulnerabilities: number; max_epss: number | null; kev_cves: string[] }[];
  vulnerabilities: ThreatIntelVulnerability[];
  vulnerabilities_truncated?: boolean;
  as_of?: string;
}

/** A validated prediction: produced only when its method passed a backtest on held-out history. */
export interface Prediction {
  kind: "forecast" | "probability";
  validated: boolean;
  horizon: string;
  target_date?: string | null;
  interval_level: number;
  method?: string;
  methods?: string[];
  estimate_label?: string;
  uncertainty: string;
  backtest?: Record<string, any>;
  not_validated?: string[];
  items: { id: string | null; name: string | null; estimate: number | null; low: number | null; high: number | null; current: number | null; unit?: string }[];
}

/** Ranked actions, each with why, the evidence and the constraints that apply. */
export interface Recommendation {
  actions: { rank: number; target: string | null; action: string; why: string; constraints: string; evidence: Record<string, any>; impact?: string | null }[];
  basis: string;
  expected_impact?: string | null;
  constraints: string[];
  validated_on?: string;
}

export interface AdhocResult {
  kind: string;
  sql?: string;
  explanation?: string;
  columns?: string[];
  rows?: Record<string, any>[];
  row_count?: number;
  errors?: string[];
  relationship?: { key: string; name: string; source: string; target: string; is_custom?: boolean };
  aggregate?: { sql: string; columns: string[]; rows: Record<string, any>[] };
  /** kind "dataset_query": the dataset and the typed request the model filled in (no SQL written) */
  dataset?: string;
  output?: string;
  request?: Record<string, any>;
  /** kind "generated_sql": why no dataset query was used */
  last_resort?: string | null;
}

export interface MessageMeta {
  investigation_id?: string;
  status?: string;
  insights?: Insight[];
  follow_ups?: string[];
  adhoc?: AdhocResult | null;
  domains?: { key: string; name: string; color?: string }[];
  entities?: { key: string; name: string; domain: string; matched_on: string; is_custom?: boolean }[];
  relationships?: { key: string; name: string; source: string; target: string; cross_domain: boolean }[];
  capabilities?: { id: string; name: string; domain: string; why?: string }[];
  blocked_capabilities?: { id: string; name: string; reason: string }[];
  data_sources?: string[];
  plan?: any;
  errors?: string[];
  duration_ms?: number;
  query_count?: number;
  views?: ExplorationView[];
  focus?: { entity_type: string; ids?: string[]; names?: string[]; view?: string; label?: string; title?: string; row_count?: number; entity_name?: string } | null;
  analysis?: AnalysisSummary | null;
  domain_scope?: DomainScope | null;
  cross_domain_suggestions?: CrossDomainSuggestion[];
  plan_view?: PlanView | null;
  question?: string;
  has_trail?: boolean;
  /** a follow-up about one signal: its evidence-backed investigation inside the signal's branch */
  drilldown?: Drilldown | null;
  /** the conversation's investigation branches, one per investigated signal */
  branches?: SignalBranch[];
}

/* ---------------------------------------------------------------- signal investigation */
export interface DrilldownStep {
  id: string;
  kind: string;
  title: string;
  status: string;
  detail?: string;
  metric?: string;
  target?: string;
}
export interface DrilldownTable {
  title: string;
  kind: "measure" | "breakdown" | "trend" | "related" | "relation" | string;
  columns: string[];
  rows: Record<string, any>[];
  target?: string;
  total?: number;
  unit?: string;
}
export interface SignalLinkView {
  from: string;
  to: string;
  kind: "child_of" | "overlaps" | "associated_with" | string;
  strong?: boolean;
  basis: { statement?: string; causal?: boolean; [k: string]: any };
}
export interface SignalRecords {
  source: string;
  columns: string[];
  rows: Record<string, any>[];
  pagination?: { page: number; page_size: number; total: number; pages?: number };
}
export interface Drilldown {
  clarify?: { text: string; options: { id: string; title: string }[] };
  signal?: {
    id: string;
    title: string;
    severity?: string;
    classification?: string;
    entity_key: string;
    entity_label: string;
    entity_count: number;
    entities: { id: string; name: string }[];
    parent?: { id: string; title: string } | null;
    investigation_id?: string;
  };
  others?: { id: string; title: string; entity_label: string }[];
  branch?: { id: string; title?: string; turns: number; new?: boolean; root_investigation_id?: string } | null;
  mode?: string;
  plan?: DrilldownStep[];
  revalidation?: { status: string; detail?: string; moved?: any[]; checked_at?: string } | null;
  sections?: { facts: string[]; interpretations: string[]; hypotheses: string[]; gaps: string[] };
  tables?: DrilldownTable[];
  records?: SignalRecords | null;
  children?: { id: string; title: string; classification: string }[];
  links?: SignalLinkView[];
  validation?: { gaps?: string[]; [k: string]: any } | null;
  package_id?: string;
  time_window?: { start?: string; end?: string; lookback_days?: number } | null;
  detection?: { capability_id?: string; capability_name?: string; criteria?: string; rule?: string; type?: string } | null;
  stopped?: string | null;
}
export interface SignalBranch {
  id: string;
  signal_id: string;
  title: string;
  entity_key: string;
  entity_count: number;
  turns: number;
  status: string;
  last_question?: string;
  child_signals: number;
  root_investigation_id?: string;
  updated_at?: string;
  runs: { investigation_id: string; question: string; status: string; at?: string }[];
}
export interface SignalDetail {
  signal: { id: string; title: string; summary?: string; parent_id?: string; branch_id?: string; root_investigation_id?: string; [k: string]: any };
  evidence: Record<string, any> | null;
  parent: { id: string; title: string } | null;
  children: { id: string; title: string; classification: string; severity?: string }[];
  links: (SignalLinkView & { other_title?: string })[];
}

/* ---------------------------------------------------------------- domain-first analysis */
export interface DomainScope {
  mode: "single" | "cross";
  primary: string | null;
  domains: string[];
  /** default | question | user_approval | follow_up | picker | job */
  requested_by: string;
  reason: string;
  suggested?: string[];
  names?: Record<string, string>;
}
export interface CrossDomainSuggestion {
  domain: string;
  domain_name: string;
  question: string;
  why: string;
  path?: string;
}
export interface PlanViewStep {
  id: string;
  kind: string;
  title: string;
  status: string;
  duration_ms?: number | null;
  python: boolean;
  steps: { name: string; type: string; python: boolean }[];
}
export interface PlanView {
  plan_id?: string | null;
  status?: string | null;
  category?: string | null;
  domain_scope?: DomainScope | null;
  scope_text: string;
  data_sources: string[];
  steps: PlanViewStep[];
  uses_python: boolean;
  python_note?: string;
}

/* ---------------------------------------------------------------- conversational exploration views */
export interface ViewQuery { purpose: string; sql: string; rows?: number; status: string }
export interface ViewStep { type: string; name: string; detail: string }
export interface Driver { factor: string; label: string; value: number | null; median: number | null; contribution: number; text: string }
export interface AppIdentity { id: string; name: string; business_unit: string; criticality: string; environment: string; internet_facing: boolean; owner?: string; team?: string }
interface ViewBase { title: string; entity_type: string; as_of: string; queries?: ViewQuery[]; analysis_steps?: ViewStep[]; excluded_domains?: { domain: string; what: string }[]; security_context?: SecurityContextBlock }
type WithContext = { context?: RowContext };
/** A number that opens as the records behind it (agents/drill.py): asking `question` runs its exact selection. */
export interface FigureDrill { id: string; question: string; count: number; noun: string; count_of?: string | null }

export interface RankedTableView extends ViewBase {
  type: "ranked_table";
  lens: "risk" | "remediation";
  lens_label: string;
  lens_description: string;
  scope: string;
  population: number;
  columns: { key: string; label: string; short?: string; format: string }[];
  factors: { key: string; label: string; weight: number }[];
  groups: string[];
  medians: Record<string, number | null>;
  rows: (AppIdentity & WithContext & { rank: number; score: number; base_score?: number; context_adjustments?: ContextAdjustment[]; metrics: Record<string, number | null>; groups: Record<string, number>; drivers: Driver[]; drill?: Record<string, FigureDrill> })[];
}
export interface ProfileLens { label: string; score: number; rank: number; of: number; drivers: Driver[]; contributions: Record<string, number> }
export interface EntityProfileView extends ViewBase {
  type: "entity_profile";
  entity: AppIdentity & WithContext;
  lenses: { risk: ProfileLens; remediation: ProfileLens };
  kpis: { key: string; label: string; value: number | null; median: number | null; format: string; worse: boolean; drill?: FigureDrill }[];
  summary: { open_vulns: number; oldest_open_days: number | null; recurring: number; backlog_growth: number; incidents_90?: number; incidents_365?: number };
  signals: { factor: string; label: string; level: string; value: number | null; median: number | null; text: string; classification: string; detection: string }[];
  vulnerabilities: Record<string, any>[];
  trend: { period: string; found: number; remediated: number; open_backlog: number }[];
  aging: Record<string, any>[];
  findings: Record<string, any>[];
  incidents: Record<string, any>[];
  servers: Record<string, any>[];
  third_parties: Record<string, any>[];
  exceptions: Record<string, any>[];
}
export interface ComparisonView extends ViewBase {
  type: "comparison";
  entities: (AppIdentity & WithContext & { scores: { risk: number; remediation: number }; ranks: { risk: number; remediation: number }; metrics: Record<string, number | null>; why: Driver[]; why_remediation: Driver[] })[];
  matrix: { factor: string; label: string; format: string; median: number | null; values: (number | null)[]; worst: number | null; drill?: (FigureDrill | null)[] }[];
  chart: Record<string, any>[];
  chart_series: string[];
  shared: { factor: string; label: string; text: string }[];
  shared_summary: string;
}
export type ExplorationView = RankedTableView | EntityProfileView | ComparisonView;

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  investigation_id?: string | null;
  meta: MessageMeta;
  created_at: string;
}

export interface Conversation {
  id: string;
  title: string;
  domain_hint: string | null;
  created_at: string;
  updated_at: string | null;
  messages?: ChatMessage[];
}

export interface TraceStep {
  seq?: number;
  node: string;
  title: string;
  summary: string;
  details: Record<string, any>;
  status: string;
  duration_ms: number;
  queries?: number;
}

export interface Investigation {
  id: string;
  mode: string;
  question: string;
  initiated_by: string;
  conversation_id: string | null;
  job_id: number | null;
  domains: string[];
  capabilities: { id: string; name: string }[];
  status: string;
  llm_provider: string;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  error_count: number;
  query_count: number;
  insight_count?: number;
  entities?: { key: string; name: string }[];
  relationships?: string[];
  queries?: { purpose: string; sql: string; tables: string[]; status: string; rows?: number; duration_ms?: number; errors?: string[]; params?: any }[];
  plan?: any;
  summary?: string;
  errors?: string[];
  steps?: TraceStep[];
  insights?: Insight[];
  has_trail?: boolean;
}

export interface JobRun {
  id: number;
  job_id: number;
  trigger: string;
  status: string;
  investigation_id: string | null;
  email_id: number | null;
  signals_found: number;
  logs: { at: string; message: string }[];
  error: string | null;
  retry_of: number | null;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
}

export interface Job {
  id: number;
  name: string;
  description: string;
  domain: string;
  capability_ids: string[];
  scope: { entity_type?: string; entity_ids?: string[] };
  lookback_days: number;
  frequency: "once" | "hourly" | "daily" | "weekly" | "monthly";
  schedule: { time?: string; day_of_week?: string; day_of_month?: number; minute?: number; run_at?: string };
  timezone: string;
  recipients: string[];
  output_format: string;
  enabled: boolean;
  schedule_description: string;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: string | null;
  last_run: JobRun | null;
  runs?: JobRun[];
}

export interface EmailMsg {
  id: number;
  subject: string;
  recipients: string[];
  mode: string;
  status: string;
  error: string | null;
  job_id: number | null;
  run_id: number | null;
  investigation_id: string | null;
  is_test: boolean;
  created_at: string;
  html_body?: string;
}

/* ------------------------------------------------------------------ Prompt Library */
export interface PromptVariable {
  name: string;
  label?: string;
  type: "text" | "number" | "select";
  required?: boolean;
  default?: string | null;
  options?: string[];
  description?: string;
}
export interface PromptItem {
  id: string;
  key: string;
  title: string;
  text: string;
  description: string;
  domain: string;
  domain_label: string;
  category: string;
  tags: string[];
  icon?: string | null;
  status: "draft" | "published" | "archived";
  visibility: "organization" | "roles";
  audience_roles: string[];
  is_featured: boolean;
  featured_order: number;
  is_active: boolean;
  published_at?: string | null;
  execution_type: string;
  execution_type_label: string;
  default_time_window?: string | null;
  default_filters: Record<string, unknown>;
  expected_outcome: string;
  variables: PromptVariable[];
  capability_ids: string[];
  version: number;
  owner: string;
  approval_status: "none" | "pending" | "approved" | "rejected";
  created_by: string;
  updated_by: string;
  created_at?: string | null;
  updated_at?: string | null;
  is_favorite?: boolean;
  usage_count?: number;
  favorite_count?: number;
}
export interface PromptPage {
  items: PromptItem[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}
export interface PromptFacet {
  key: string;
  label: string;
  count?: number;
}
export interface PromptAdminPage extends PromptPage {
  facets: { domains: PromptFacet[]; categories: string[]; owners: string[]; execution_types: PromptFacet[] };
  identity: { user: string; role: string; can_author: boolean; can_publish: boolean; can_feature: boolean };
}
export interface PromptDetail extends PromptItem {
  versions: { version: number; snapshot: Record<string, any>; change_note: string; created_by: string; created_at: string }[];
  history: { at: string; actor: string; role: string; action: string; version?: number | null; details: Record<string, any> }[];
  recent_executions: { id: number; version: number; user_id: string; conversation_id?: string | null; investigation_id?: string | null; outcome: string; executed_at: string }[];
}

/* ---------------------------------------------------------------- execution trail (agent/secforce_agent/agents/trail.py) */
export interface TrailQuery {
  purpose: string;
  /** sql (default), api (REST call) or mcp (MCP tool call) */
  kind?: string;
  sql: string;
  tables?: string[];
  params?: Record<string, unknown>;
  status: string;
  rows?: number;
  duration_ms?: number;
  truncated?: boolean;
  errors?: string[];
}
export interface TrailSandbox {
  id: string;
  purpose: string;
  code_origin: string;
  code: string;
  backend: string;
  status: string;
  duration_ms: number;
  error?: string | null;
  result?: unknown;
  stdout?: string;
}
export interface TrailNode {
  node: string;
  title: string;
  summary: string;
  status: string;
  duration_ms: number;
  details: Record<string, unknown>;
  queries: TrailQuery[];
}
export interface TrailStep {
  id: string;
  name: string;
  type: string;
  description?: string;
  status: string;
  duration_ms: number;
  python: boolean;
  function?: string | null;
  args?: Record<string, unknown> | null;
  output?: unknown;
  queries: TrailQuery[];
  sandbox?: TrailSandbox;
}
export interface TrailRun {
  capability_id: string;
  capability_name: string;
  status: string;
  duration_ms?: number | null;
  message?: string | null;
  signal_count: number;
  playbook?: string | null;
  detection_criteria?: string | null;
  methodology?: string | null;
  steps: TrailStep[];
}
export interface TrailSignal {
  id?: string;
  rank?: number;
  title: string;
  capability_id?: string;
  capability_name?: string;
  classification?: string;
  severity?: string;
  priority?: number;
  confidence?: number;
  affected_count?: number;
  detection_criteria?: string;
  how_discovered?: string;
  baseline_comparison?: unknown;
  metrics?: unknown;
}
export interface TrailStage {
  key: "understand" | "domain" | "context" | "capabilities" | "plan" | "execute" | "signals" | "output";
  title: string;
  description: string;
  status: string;
  duration_ms: number;
  nodes: TrailNode[];
  highlights?: Record<string, any>;
}
export interface ExecutionTrail {
  investigation_id: string;
  question: string;
  status: string;
  llm_provider?: string;
  started_at?: string | null;
  duration_ms?: number | null;
  stages: TrailStage[];
  functions: Record<string, { name: string; description: string; kind: string; module: string; source: string }>;
  totals: { nodes: number; queries: number; python_steps: number; sandbox_runs: number; capabilities: number; signals: number; duration_ms: number };
}
