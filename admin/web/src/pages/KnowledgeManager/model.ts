/* AI Knowledge Manager: types and hooks for /api/knowledge-manager (the admin API owns all of it). */
import { useQuery } from "@tanstack/react-query";
import { api } from "@shared/services/api";

export const KM = "/api/knowledge-manager";

export interface KmSuggestion { label: string; message: string }
export interface KmQuestion { id: string; question: string; why?: string; suggestions?: string[]; optional?: boolean }
export interface KmRecommendation { type?: string; severity?: string; message: string; options?: { action: string; label: string }[] }
export interface KmStep { node: string; title: string; summary: string; ms: number }
export interface KmTrace { tool: string; scope?: string; ms?: number; denied?: boolean; reason?: string; args?: Record<string, unknown> }
export interface KmFinding {
  dimension: string; severity: "error" | "warning" | "info"; code: string; message: string; guidance?: string; source?: string; item?: string;
  related?: { kind: string; key: string; name?: string; status?: string }[]; options?: { action: string; label: string }[];
}
export interface KmReviewItem { rank: number; priority: string; why: string; action: string; category: string; component: string; target: { kind: string; kind_label: string; key: string; name: string } }
export interface KmReview {
  domain: string | null; focus?: string | null; total: number; changes_made: number; by_severity: Record<string, number>; counts: Record<string, number>;
  findings: { category: string; category_label: string; severity: string; message: string; record: { kind: string; kind_label: string; key: string; name: string; status: string } }[];
  remediation_plan: KmReviewItem[]; note?: string;
}
export interface KmMessage {
  id: string; role: "user" | "assistant"; content: string; created_at: string | null;
  meta: {
    status?: string; intent?: { operation: string; components: string[]; subject: string; domain?: string | null; reasoning?: string };
    questions?: KmQuestion[]; recommendations?: KmRecommendation[]; suggestions?: KmSuggestion[]; change_set_id?: string | null;
    steps?: KmStep[]; trace?: KmTrace[]; review?: KmReview | null; llm?: { provider: string; model: string; live: boolean }; ms?: number;
  };
}
export interface KmItem {
  id: number; seq: number; component: string; target_kind: string; kind_label: string; target_key: string;
  action: "create" | "update" | "reuse" | "verify" | "retire"; status: string; title: string; reason: string; depends_on: string[];
  proposed: { name?: string; domain?: string | null; description?: string; spec?: Record<string, any> }; provenance: Record<string, string>;
  base_version: number | null; artifact_version: number | null; error: string | null; registry_kind: string | null;
  validation: { ok?: boolean; findings?: KmFinding[]; summary?: { errors: number; warnings: number }; at?: string };
  existing: { kind: string; key: string; name: string; status: string; version?: number; published_version?: number | null; description?: string; spec?: Record<string, any> } | null;
}
export interface KmChangeSet {
  id: string; session_id: string | null; title: string; objective: string; domain: string | null; status: string;
  created_by: string; submitted_by: string | null; approved_by: string | null; published_by: string | null;
  validation: { ok?: boolean; errors?: number; warnings?: number; by_dimension?: Record<string, Record<string, number>>; at?: string };
  history: { at: string; actor: string; role: string; action: string; from: string; to: string; note?: string }[];
  items: KmItem[]; graph: { nodes: { id: string; item_id: number; kind: string; component: string; action: string; status: string; label: string }[]; edges: { from: string; to: string }[]; order: string[] };
  created_at: string | null; updated_at: string | null; result?: { ok: boolean; status: string; items: { key: string; status: string; error?: string }[] };
}
export interface KmSession {
  id: string; title: string; owner: string; domain: string | null; status: string; created_at: string | null; updated_at: string | null;
  state: { change_set_id?: string | null; questions?: KmQuestion[]; subject?: string | null; operation?: string | null };
  messages?: KmMessage[]; change_set?: KmChangeSet | null; change_sets?: { id: string; title: string; status: string }[];
}
export interface KmMeta {
  agent: string; starters: string[]; llm: { provider: string; model: string; live: boolean };
  components: { key: string; label: string; help: string; kinds: string[] }[]; tools: { name: string; scope: string; description: string }[];
  actor: { user: string; role: string; can_author: boolean; can_approve: boolean }; agent_scopes: string[]; human_only: string[];
}
export interface KmTurn { message: KmMessage; change_set: KmChangeSet | null; session: KmSession }

export const useKmMeta = () => useQuery({ queryKey: ["km", "meta"], queryFn: () => api.get<KmMeta>(`${KM}/meta`), staleTime: 60_000 });
export const useKmSessions = () => useQuery({ queryKey: ["km", "sessions"], queryFn: () => api.get<KmSession[]>(`${KM}/sessions`) });
export const useKmSession = (id?: string | null) =>
  useQuery({ queryKey: ["km", "session", id], queryFn: () => api.get<KmSession>(`${KM}/sessions/${id}`), enabled: !!id });

export interface KmChangeSetRow { id: string; title: string; status: string; domain: string | null; created_by: string; items: number; session_id: string | null; updated_at: string | null }
export const useKmChangeSets = (status: string, enabled = true) =>
  useQuery({ queryKey: ["km", "change-sets", status], queryFn: () => api.get<KmChangeSetRow[]>(`${KM}/change-sets?status=${status}`), enabled });
export const useKmChangeSet = (id?: string | null) =>
  useQuery({ queryKey: ["km", "change-set", id], queryFn: () => api.get<KmChangeSet>(`${KM}/change-sets/${id}`), enabled: !!id });

export const COMPONENT_LABEL: Record<string, string> = {
  security_context: "Security Context", ontology: "Ontology & Semantics", metrics: "Metrics & Business Rules", analytical_catalog: "Analytical Catalog",
  playbooks: "Analytical Playbooks", data_access: "Data Access & Queries", policies: "Policies & Output Contracts",
};
export const DIMENSION_LABEL: Record<string, string> = {
  duplicate: "Duplicates", semantic_conflict: "Semantic conflicts", dependency: "Dependencies", schema: "Schema & technical", lifecycle: "Lifecycle & governance",
};
export const ACTION_TONE: Record<string, string> = {
  create: "bg-emerald-50 text-emerald-700 border-emerald-200", update: "bg-blue-50 text-blue-700 border-blue-200",
  reuse: "bg-slate-50 text-slate-600 border-slate-200", verify: "bg-slate-50 text-slate-600 border-slate-200", retire: "bg-amber-50 text-amber-700 border-amber-200",
};
export const ACTION_LABEL: Record<string, string> = { create: "New", update: "Update", reuse: "Reused", verify: "Validated", retire: "Retire" };

/** Where a field's value came from: the SME, an existing approved record, or the agent's recommendation. */
export function provenanceKind(v: string | undefined): "user" | "existing" | "agent" | "unknown" {
  if (!v) return "unknown";
  if (v.startsWith("user")) return "user";
  if (v.startsWith("existing")) return "existing";
  if (v.startsWith("agent")) return "agent";
  return "unknown";
}

export const findingsOf = (cs?: KmChangeSet | null): KmFinding[] => (cs?.items ?? []).flatMap((i) => (i.validation?.findings ?? []).map((f) => ({ ...f, item: f.item ?? i.target_key })));

/** The Admin portal page that owns a record, so a preview can link to it. */
export function recordHref(kind: string, key: string): string {
  const k = kind.replace(/_revision$/, "");
  if (k === "security_context") return `/admin/security-context/${encodeURIComponent(key)}`;
  if (k === "capability") return `/admin/catalog/${encodeURIComponent(key)}`;
  if (k === "playbook") return `/admin/playbooks/${encodeURIComponent(key)}`;
  if (k.startsWith("ontology")) return "/admin/ontology";
  return `/admin/studio/${k}/${encodeURIComponent(key)}`;
}
