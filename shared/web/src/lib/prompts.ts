import { AlarmClock, Building2, Clock, FileCheck, Filter, Layers, MessageSquareText, Radar, Search, Server, Shield, ShieldAlert, Sparkles, TrendingUp, Users, Wrench, type LucideIcon } from "lucide-react";
import type { PromptItem, PromptVariable } from "@shared/types";

/** Icons an administrator can pick for a prompt (stored as the key). */
export const PROMPT_ICONS: Record<string, LucideIcon> = {
  "message-square": MessageSquareText,
  layers: Layers,
  wrench: Wrench,
  server: Server,
  building: Building2,
  users: Users,
  "trending-up": TrendingUp,
  filter: Filter,
  radar: Radar,
  clock: Clock,
  shield: Shield,
  "shield-alert": ShieldAlert,
  "file-check": FileCheck,
  search: Search,
  sparkles: Sparkles,
  alarm: AlarmClock,
};

export function promptIcon(key?: string | null): LucideIcon {
  return (key && PROMPT_ICONS[key]) || MessageSquareText;
}

const PLACEHOLDER = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_]{0,40})\s*\}\}/g;

export function placeholders(text: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(PLACEHOLDER)) if (!out.includes(m[1])) out.push(m[1]);
  return out;
}

/** Mirrors the server's cleaning (app.prompts.service._clean_value) for the preview; the server re-validates on execute. */
export function cleanValue(v: unknown): string {
  return String(v ?? "")
    .replace(/[\x00-\x1f\x7f]+/g, " ")
    .replace(/\{\{|\}\}/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 200);
}

export function effectiveValues(vars: PromptVariable[], values: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const v of vars) {
    const val = cleanValue(values[v.name]) || cleanValue(v.default ?? "");
    if (val) out[v.name] = val;
  }
  return out;
}

export function validateValues(vars: PromptVariable[], values: Record<string, string>): Record<string, string> {
  const eff = effectiveValues(vars, values);
  const errors: Record<string, string> = {};
  for (const v of vars) {
    const val = eff[v.name];
    const label = v.label || v.name;
    if (!val) {
      if (v.required) errors[v.name] = `${label} is required`;
      continue;
    }
    if (v.type === "number" && Number.isNaN(Number(val))) errors[v.name] = `${label} must be a number`;
    if (v.type === "select" && v.options?.length && !v.options.includes(val)) errors[v.name] = `Choose one of the options`;
  }
  return errors;
}

export function resolvePromptText(p: Pick<PromptItem, "text" | "variables">, values: Record<string, string>): string {
  const eff = effectiveValues(p.variables ?? [], values);
  return p.text.replace(PLACEHOLDER, (_m, name: string) => eff[name] ?? `{{${name}}}`).replace(/\s{2,}/g, " ").trim();
}

export const EXECUTION_TYPE_LABELS: Record<string, string> = {
  retrieval: "Data Retrieval",
  descriptive: "Descriptive Analysis",
  diagnostic: "Diagnostic Analysis",
  discovery: "Autonomous Discovery",
};
