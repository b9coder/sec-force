import { useQuery } from "@tanstack/react-query";
import { api } from "@shared/services/api";
import type { AnalysisPlan, AuditEntry, EvalRunRec, StudioDetail, StudioItem } from "@shared/types";

export interface StudioOverview {
  identity: { user: string; role: string; can_author: boolean; can_approve: boolean; roles: string[] };
  kinds: { kind: string; label: string; counts: Record<string, number> }[];
  ontology: { entities: number; relationships: number };
  capabilities: { total: number; draft: number };
  playbooks: { total: number; draft: number };
  review_queue: StudioItem[];
  open_gaps: number;
  open_observations: number;
  governance: Record<string, any>;
  recent_activity: AuditEntry[];
}

export const useStudioOverview = () => useQuery({ queryKey: ["studio", "overview"], queryFn: () => api.get<StudioOverview>("/api/studio/overview") });
export const useRegistry = (kind: string, params = "") =>
  useQuery({ queryKey: ["studio", kind, "list", params], queryFn: () => api.get<StudioItem[]>(`/api/studio/${kind}${params}`) });
export const useRegistryItem = (kind?: string, key?: string) =>
  useQuery({ queryKey: ["studio", kind, "item", key], queryFn: () => api.get<StudioDetail>(`/api/studio/${kind}/${encodeURIComponent(key!)}`), enabled: !!kind && !!key });
export const useReviewQueue = () => useQuery({ queryKey: ["studio", "queue"], queryFn: () => api.get<StudioItem[]>("/api/studio/governance/queue") });
export const useAudit = (params = "") => useQuery({ queryKey: ["studio", "audit", params], queryFn: () => api.get<AuditEntry[]>(`/api/studio/audit${params}`) });
export const useGaps = () => useQuery({ queryKey: ["studio", "gaps"], queryFn: () => api.get<any[]>("/api/studio/gaps") });
export const useObservations = () => useQuery({ queryKey: ["studio", "observations"], queryFn: () => api.get<any[]>("/api/studio/observations") });
export const usePlans = (params = "") => useQuery({ queryKey: ["plans", params], queryFn: () => api.get<AnalysisPlan[]>(`/api/plans${params}`), refetchInterval: 15_000 });
export const usePlan = (id?: string) => useQuery({ queryKey: ["plan", id], queryFn: () => api.get<AnalysisPlan>(`/api/plans/${id}`), enabled: !!id });
export const useEvalRuns = () => useQuery({ queryKey: ["eval-runs"], queryFn: () => api.get<EvalRunRec[]>("/api/evaluation/runs") });
export const useEvalRun = (id?: string | null) => useQuery({ queryKey: ["eval-run", id], queryFn: () => api.get<EvalRunRec>(`/api/evaluation/runs/${id}`), enabled: !!id });
