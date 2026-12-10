import { BookMarked, ClipboardList, CloudDownload, BookOpen, BrainCircuit, ClipboardCheck, Database, FileJson, GitBranch, MessageSquareText, Network, Settings, ShieldCheck, Sigma, BookText, TerminalSquare, Workflow, type LucideIcon } from "lucide-react";
import { KIND_MAP } from "@/pages/Studio/kinds";

/**
 * Every Admin portal destination, once, with one name. The sidebar and the Admin overview are both built from this list,
 * so an area cannot appear twice under different names.
 */
export interface AdminArea {
  to: string;
  label: string;
  icon: LucideIcon;
  description: string;
  /** registry kind, for "N published" counts */
  kind?: string;
}
export interface AdminGroup {
  title: string;
  description: string;
  areas: AdminArea[];
}

export const ADMIN_GROUPS: AdminGroup[] = [
  {
    title: "Conversational knowledge management",
    description: "Manage all of the agent's knowledge conversationally: it finds what exists, plans and validates changes, and drafts them for approval.",
    areas: [
      { to: "/admin/knowledge-manager", label: "AI Knowledge Manager", icon: BrainCircuit, description: "Describe what you want to define, measure, detect or review. The Security Knowledge Manager reuses existing knowledge, validates every change across all seven components and routes it through approval." },
    ],
  },
  {
    title: "Agent Intelligence Studio",
    description: "What the agent knows and how it reasons. Definitions are versioned; agents only use published versions.",
    areas: [
      { to: "/admin/ontology", label: "Ontology", icon: Network, description: "Entities, attributes, sensitivity, source tables and relationships: how the agent understands your security data." },
      { to: "/admin/security-context", label: "Security Context Management", icon: BookMarked, kind: "security_context", description: "SME-managed security definitions, classification criteria, risk rules, interpretation guidance and policies. Agents use only approved, published versions." },
      { to: "/admin/studio/glossary_term", label: "Business Glossary", icon: BookText, kind: "glossary_term", description: KIND_MAP.glossary_term.description },
      { to: "/admin/studio/metric", label: "Metric Registry", icon: Sigma, kind: "metric", description: KIND_MAP.metric.description },
      { to: "/admin/catalog", label: "Analytical Catalog", icon: BookOpen, description: "The analytical capabilities the agent can run: detection criteria, metrics, evidence, scoring and follow-ups." },
      { to: "/admin/playbooks", label: "Playbooks", icon: Workflow, description: "Ordered, conditional analysis steps that capabilities run: SQL, approved queries, metrics, relationships, sandboxed Python, LLM, approvals." },
      { to: "/admin/studio/action", label: "Actions Catalog", icon: ClipboardList, kind: "action", description: KIND_MAP.action.description },
      { to: "/admin/studio/query_template", label: "Query Registry", icon: TerminalSquare, kind: "query_template", description: "Approved parameterised queries and the data sources behind them." },
      { to: "/admin/studio/policy", label: "Agent Policies", icon: ShieldCheck, kind: "policy", description: KIND_MAP.policy.description },
      { to: "/admin/studio/output_schema", label: "Output Schemas", icon: FileJson, kind: "output_schema", description: KIND_MAP.output_schema.description },
    ],
  },
  {
    title: "Quality & governance",
    description: "Test changes before they reach analysts, approve them, and see what was flagged.",
    areas: [
      { to: "/admin/evaluation", label: "Evaluation & Testing", icon: ClipboardCheck, description: "Regression runs over evaluation cases, latency and cost, failures and human feedback." },
      { to: "/admin/governance", label: "Governance", icon: GitBranch, description: "Review queue, approvals, audit trail, capability gaps and agent observations." },
    ],
  },
  {
    title: "Analyst experience",
    description: "What analysts see when they start a conversation.",
    areas: [
      { to: "/admin/prompts", label: "Prompt Management", icon: MessageSquareText, description: "Featured prompts, the searchable prompt library, publication and usage analytics." },
    ],
  },
  {
    title: "Data & configuration",
    description: "The underlying records, external intelligence feeds and platform settings.",
    areas: [
      { to: "/admin/external-sources", label: "External Data Sources", icon: CloudDownload, description: "Threat intelligence feeds (CISA KEV, FIRST EPSS): sync schedule, status, Refresh Now, sync history and audit trail." },
      { to: "/admin/explorer", label: "Data Explorer", icon: Database, description: "Browse entity records, follow relationships and preview governed SQL." },
      { to: "/admin/settings", label: "Settings", icon: Settings, description: "Language model provider, email delivery and other configuration." },
    ],
  },
];

export const ADMIN_AREAS: AdminArea[] = ADMIN_GROUPS.flatMap((g) => g.areas);
