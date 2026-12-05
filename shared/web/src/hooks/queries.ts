import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@shared/services/api";
import type { Capability, Domain, Entity, ExecutionTrail, GraphData, Investigation, Job, Playbook, Relationship, Conversation, EmailMsg, Insight } from "@shared/types";

export const useDomains = () => useQuery({ queryKey: ["domains"], queryFn: () => api.get<Domain[]>("/api/domains"), staleTime: 60_000 });
export const useEntities = (domain?: string) =>
  useQuery({ queryKey: ["entities", domain ?? "all"], queryFn: () => api.get<Entity[]>(`/api/ontology/entities${domain && domain !== "all" ? `?domain=${domain}` : ""}`) });
export const useEntity = (key?: string | null) =>
  useQuery({ queryKey: ["entity", key], queryFn: () => api.get<Entity>(`/api/ontology/entities/${key}`), enabled: !!key });
export const useRelationships = () => useQuery({ queryKey: ["relationships"], queryFn: () => api.get<Relationship[]>("/api/ontology/relationships") });
export const useGraph = (domain?: string) =>
  useQuery({ queryKey: ["graph", domain ?? "all"], queryFn: () => api.get<GraphData>(`/api/ontology/graph${domain && domain !== "all" ? `?domain=${domain}` : ""}`) });
export const useTables = () =>
  useQuery({ queryKey: ["tables"], queryFn: () => api.get<{ table: string; columns: { name: string; data_type: string }[]; registered: boolean; kind: string | null; domain: string | null; entity: string | null }[]>("/api/ontology/tables") });
export const useCapabilities = () => useQuery({ queryKey: ["capabilities"], queryFn: () => api.get<Capability[]>("/api/capabilities") });
export const useCapability = (id?: string | null) =>
  useQuery({ queryKey: ["capability", id], queryFn: () => api.get<Capability>(`/api/capabilities/${id}`), enabled: !!id });
export const usePlaybooks = () => useQuery({ queryKey: ["playbooks"], queryFn: () => api.get<Playbook[]>("/api/playbooks") });
export const usePlaybookMeta = () =>
  useQuery({ queryKey: ["playbook-meta"], queryFn: () => api.get<{ step_types: string[]; functions: { name: string; description: string; kind: string }[] }>("/api/playbooks/meta"), staleTime: Infinity });
export const useConversations = () => useQuery({ queryKey: ["conversations"], queryFn: () => api.get<Conversation[]>("/api/chat/conversations") });
export const useInvestigations = (params = "") => useQuery({ queryKey: ["investigations", params], queryFn: () => api.get<Investigation[]>(`/api/investigations${params}`), refetchInterval: 15_000 });
export const useInvestigation = (id?: string) =>
  useQuery({ queryKey: ["investigation", id], queryFn: () => api.get<Investigation>(`/api/investigations/${id}`), enabled: !!id });
export const useInvestigationTrail = (id?: string | null, enabled = true) =>
  useQuery({ queryKey: ["investigation-trail", id], queryFn: () => api.get<ExecutionTrail>(`/api/investigations/${id}/trail`), enabled: !!id && enabled, retry: false });
export const useJobs = () => useQuery({ queryKey: ["jobs"], queryFn: () => api.get<Job[]>("/api/jobs"), refetchInterval: 10_000 });
export const useJob = (id?: number | null) => useQuery({ queryKey: ["job", id], queryFn: () => api.get<Job>(`/api/jobs/${id}`), enabled: !!id, refetchInterval: 4000 });
export const useOutbox = () => useQuery({ queryKey: ["outbox"], queryFn: () => api.get<EmailMsg[]>("/api/email/outbox"), refetchInterval: 10_000 });
export const useInsights = (q = "") => useQuery({ queryKey: ["insights", q], queryFn: () => api.get<Insight[]>(`/api/insights${q}`) });
export const useSettings = () => useQuery({ queryKey: ["settings"], queryFn: () => api.get<any>("/api/settings") });

/** Mutation helper: toasts errors, invalidates given keys on success. */
export function useApiMutation<TVars, TRes = any>(fn: (v: TVars) => Promise<TRes>, opts: { invalidate?: string[][]; success?: string | ((r: TRes) => string); onSuccess?: (r: TRes) => void } = {}) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (r) => {
      (opts.invalidate || []).forEach((k) => qc.invalidateQueries({ queryKey: k }));
      if (opts.success) toast.success(typeof opts.success === "function" ? opts.success(r) : opts.success);
      opts.onSuccess?.(r);
    },
    onError: (e: any) => toast.error(e?.message || "Request failed"),
  });
}
