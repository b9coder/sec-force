import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@shared/services/api";
import type { PromptAdminPage, PromptDetail, PromptFacet, PromptItem, PromptPage } from "@shared/types";

const qs = (params: Record<string, string | number | undefined | null>) => {
  const s = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "") as [string, string][]).toString();
  return s ? `?${s}` : "";
};

export const useFeaturedPrompts = () =>
  useQuery({ queryKey: ["prompts", "featured"], queryFn: () => api.get<{ items: PromptItem[]; limit: number; default_tab: string }>("/api/prompts/featured") });
export const useFavoritePrompts = (q = "", domain = "") =>
  useQuery({ queryKey: ["prompts", "favorites", q, domain], queryFn: () => api.get<{ items: PromptItem[] }>(`/api/prompts/favorites${qs({ q, domain })}`) });
export const usePromptLibrary = (params: { q?: string; domain?: string; category?: string; execution_type?: string; sort?: string; page?: number; page_size?: number }, enabled = true) =>
  useQuery({ queryKey: ["prompts", "library", params], queryFn: () => api.get<PromptPage>(`/api/prompts/library${qs(params)}`), enabled, placeholderData: (prev) => prev });
export const usePromptDomains = () => useQuery({ queryKey: ["prompts", "domains"], queryFn: () => api.get<PromptFacet[]>("/api/prompts/domains"), staleTime: 60_000 });
export const usePromptCategories = (domain = "") =>
  useQuery({ queryKey: ["prompts", "categories", domain], queryFn: () => api.get<PromptFacet[]>(`/api/prompts/categories${qs({ domain })}`), staleTime: 60_000 });

export const useAdminPrompts = (params: Record<string, string | number | undefined>) =>
  useQuery({ queryKey: ["admin-prompts", "list", params], queryFn: () => api.get<PromptAdminPage>(`/api/admin/prompts${qs(params)}`), placeholderData: (prev) => prev });
export const useAdminPrompt = (id?: string) =>
  useQuery({ queryKey: ["admin-prompts", "item", id], queryFn: () => api.get<PromptDetail>(`/api/admin/prompts/${id}`), enabled: !!id });
export const usePromptSettings = () =>
  useQuery({ queryKey: ["admin-prompts", "settings"], queryFn: () => api.get<{ featured_limit: number; default_tab: string }>("/api/admin/prompts/settings") });
export const usePromptAnalytics = (params: Record<string, string | undefined>) =>
  useQuery({ queryKey: ["admin-prompts", "analytics", params], queryFn: () => api.get<any>(`/api/admin/prompts/analytics${qs(params)}`) });

type Lists = { items: PromptItem[] };

/** Bookmark / unbookmark with an immediate UI update across every cached prompt list; reverts if the API call fails. */
export function useToggleFavorite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ prompt, favorite }: { prompt: PromptItem; favorite: boolean }) =>
      favorite ? api.post(`/api/prompts/${prompt.id}/favorite`) : api.del(`/api/prompts/${prompt.id}/favorite`),
    onMutate: async ({ prompt, favorite }) => {
      await qc.cancelQueries({ queryKey: ["prompts"] });
      const snapshot = qc.getQueriesData<Lists>({ queryKey: ["prompts"] });
      for (const [key, data] of snapshot) {
        if (!data || !Array.isArray((data as Lists).items)) continue;
        const isFavList = (key as QueryKey)[1] === "favorites";
        const items = (data as Lists).items
          .map((p) => (p.id === prompt.id ? { ...p, is_favorite: favorite } : p))
          .filter((p) => !(isFavList && !favorite && p.id === prompt.id));
        qc.setQueryData(key, { ...data, items });
      }
      return { snapshot };
    },
    onError: (e: any, { favorite }, ctx) => {
      ctx?.snapshot.forEach(([key, data]) => qc.setQueryData(key, data));
      toast.error(`Could not ${favorite ? "add the prompt to" : "remove the prompt from"} favorites: ${e?.message ?? "request failed"}`);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["prompts", "favorites"] }),
  });
}
