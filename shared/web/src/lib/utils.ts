import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatValue(v: unknown, fmt?: string | null): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  if (Number.isNaN(n) || typeof v === "boolean") return String(v);
  switch (fmt) {
    case "pct":
    case "ratio":
      return `${(n * 100).toFixed(n < 0.1 && n > 0 ? 1 : 0)}%`;
    case "pct_change":
      return `${n >= 0 ? "+" : ""}${(n * 100).toFixed(0)}%`;
    case "int":
      return Math.round(n).toLocaleString();
    case "currency":
      return n.toLocaleString(undefined, { maximumFractionDigits: 0 });
    case "days":
      return `${n.toFixed(1)} d`;
    case "hours":
      return `${n.toFixed(1)} h`;
    default:
      return Math.abs(n) >= 1000 ? Math.round(n).toLocaleString() : String(Math.round(n * 100) / 100);
  }
}

export function formatCell(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString() : String(Math.round(v * 1000) / 1000);
  if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T/.test(v)) return v.replace("T", " ").slice(0, 16);
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

export function timeAgo(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso).getTime();
  const s = Math.round((Date.now() - d) / 1000);
  if (s < 0) {
    const f = -s;
    if (f < 3600) return `in ${Math.round(f / 60)} min`;
    if (f < 86400) return `in ${Math.round(f / 3600)} h`;
    return `in ${Math.round(f / 86400)} d`;
  }
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function msToHuman(ms?: number | null): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export const SEVERITY_ORDER = ["critical", "high", "medium", "low"] as const;
export const SEVERITY_COLORS: Record<string, string> = {
  critical: "#b91c1c",
  high: "#ea580c",
  medium: "#ca8a04",
  low: "#16a34a",
};
export const DOMAIN_FALLBACK_COLORS: Record<string, string> = {
  vulnerability: "#2563eb",
  soc: "#dc2626",
  third_party: "#7c3aed",
};
export const CHART_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
