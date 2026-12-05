/* Security Context Management: the vocabulary the editor needs, served by /api/studio/context/meta, and helpers. */
import { useQuery } from "@tanstack/react-query";
import { api } from "@shared/services/api";

export const KIND = "security_context";

export interface ContextMeta {
  categories: { key: string; label: string; help: string }[];
  operators: { key: string; label: string; needs_value: boolean }[];
  effects: { key: string; label: string }[];
  metric_refs: string[];
  entities: { key: string; name: string; domain: string | null; attributes: { name: string; type: string; description: string }[]; related: string[] }[];
  classifications: { label: string; term: string; entity: string | null; key: string; status: string }[];
  domains: { key: string; name: string }[];
}
export interface ContextOverview {
  categories: { key: string; label: string; total: number; statuses: Record<string, number> }[];
  total: number;
  in_use_by_agents: number;
  pending_approval: number;
  samples: number;
}
export interface ContextPreview {
  question: string;
  domains: string[];
  entities: string[];
  considered: number;
  excluded_by_domain: number;
  selected: { key: string; name: string; version: number; category_label: string; definition: string; sample: boolean; why: string[] }[];
}

export const useContextMeta = () => useQuery({ queryKey: ["studio", "context", "meta"], queryFn: () => api.get<ContextMeta>("/api/studio/context/meta"), staleTime: 60_000 });
export const useContextOverview = () => useQuery({ queryKey: ["studio", "context", "overview"], queryFn: () => api.get<ContextOverview>("/api/studio/context/overview") });

/** A condition tree node: a group of rules, or one rule. */
export type Rule = Record<string, any>;
export interface Group { match: "any" | "all"; rules: (Rule | Group)[] }
export const isGroup = (r: any): r is Group => r && Array.isArray(r.rules);
export type RuleKind = "attribute" | "classification" | "metric" | "estate";
export function ruleKind(r: Rule): RuleKind {
  if ("estate" in r) return "estate";
  if ("classification" in r) return "classification";
  if ("metric" in r) return "metric";
  return "attribute";
}

export const CATEGORY_TEMPLATES: Record<string, Record<string, any>> = {
  security_definition: { category: "security_definition", definition: "", applies_to: { entity: "" }, keywords: [] },
  classification_criteria: {
    category: "classification_criteria", definition: "", applies_to: { entity: "application" },
    classification: { label: "", term: "" }, conditions: { match: "any", rules: [] }, keywords: [],
  },
  risk_prioritization: {
    category: "risk_prioritization", definition: "", applies_to: { entity: "vulnerability", related: ["application"] },
    conditions: { match: "all", rules: [] }, effect: { action: "elevate_priority", points: 10 }, keywords: [],
  },
  interpretation_guidance: { category: "interpretation_guidance", definition: "", applies_to: { entity: "application" }, conditions: { match: "all", rules: [] }, effect: { action: "flag" }, keywords: [] },
  policy_exception: { category: "policy_exception", definition: "", applies_to: { entity: "" }, conditions: { match: "all", rules: [] }, effect: { action: "require" }, keywords: [] },
};

export function lines(v: string): string[] {
  return v.split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
}
