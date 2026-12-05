import { ApiError, identityHeaders } from "@shared/services/api";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

/** RFC 4180 CSV of `rows` limited to `columns` (all keys of the first row when omitted). */
export function toCsv(columns: string[] | undefined, rows: Record<string, any>[]): string {
  const cols = columns?.length ? columns : Object.keys(rows[0] ?? {});
  const cell = (v: any) => {
    if (v == null) return "";
    const s = typeof v === "object" ? JSON.stringify(v) : String(v);
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [cols.map(cell).join(","), ...rows.map((r) => cols.map((c) => cell(r[c])).join(","))].join("\r\n") + "\r\n";
}

export function slug(s: string): string {
  return (s || "data").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 80) || "data";
}

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Download rows already in the browser (a table the answer shows in full). */
export function downloadRows(name: string, columns: string[] | undefined, rows: Record<string, any>[]): void {
  saveBlob(new Blob(["﻿" + toCsv(columns, rows)], { type: "text/csv;charset=utf-8" }), `${slug(name)}.csv`);
}

/**
 * Download every record an answer retrieved: the server re-runs the query it stored with the answer, under the
 * caller's policy (row cap, masking). Returns the row count and whether the policy cap truncated it.
 */
export async function downloadRecords(investigationId: string, viewIndex: number, fallbackName: string): Promise<{ rows: number; truncated: boolean; cap: number }> {
  const res = await fetch(`${BASE}/api/investigations/${encodeURIComponent(investigationId)}/views/${viewIndex}/export.csv`, { headers: identityHeaders() });
  if (!res.ok) {
    let msg = `Export failed (${res.status})`;
    try {
      msg = (await res.json())?.detail ?? msg;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, msg);
  }
  const blob = await res.blob();
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? `${slug(fallbackName)}.csv`;
  saveBlob(blob, name);
  return { rows: Number(res.headers.get("X-Row-Count") ?? 0), truncated: res.headers.get("X-Truncated") === "true", cap: Number(res.headers.get("X-Row-Cap") ?? 0) };
}
