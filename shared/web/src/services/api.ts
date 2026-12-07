const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

export class ApiError extends Error {
  status: number;
  details: unknown;
  constructor(status: number, message: string, details?: unknown) {
    super(message);
    this.status = status;
    this.details = details;
  }
}

function errorMessage(body: any, status: number): string {
  const d = body?.detail;
  if (!d) return `Request failed (${status})`;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((e: any) => `${(e.loc || []).slice(1).join(".")}: ${e.msg}`).join("; ");
  if (d.message) return d.errors?.length ? `${d.message}: ${d.errors.join("; ")}` : d.message;
  return JSON.stringify(d);
}

/** Who the UI acts as for governance actions. SecForce has no login yet: the API trusts these headers (see docs/agent-intelligence.md). */
const IDENTITY_KEY = "secforce.identity";
export function getIdentity(): { user: string; role: string } | null {
  try {
    const v = typeof localStorage !== "undefined" ? localStorage.getItem(IDENTITY_KEY) : null;
    return v ? JSON.parse(v) : null;
  } catch {
    return null;
  }
}
export function setIdentity(v: { user: string; role: string } | null) {
  if (v) localStorage.setItem(IDENTITY_KEY, JSON.stringify(v));
  else localStorage.removeItem(IDENTITY_KEY);
}
export function identityHeaders(): Record<string, string> {
  const id = getIdentity();
  return id ? { "X-SecForce-User": id.user, "X-SecForce-Role": id.role } : {};
}

export async function request<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const res = await fetch(`${BASE}${path}`, {
    ...rest,
    headers: { ...(json !== undefined ? { "Content-Type": "application/json" } : {}), ...identityHeaders(), ...(rest.headers || {}) },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  });
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let body: any = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok) throw new ApiError(res.status, errorMessage(body, res.status), body?.detail);
  return body as T;
}

export const api = {
  get: <T>(p: string) => request<T>(p),
  post: <T>(p: string, json?: unknown) => request<T>(p, { method: "POST", json: json ?? {} }),
  put: <T>(p: string, json?: unknown) => request<T>(p, { method: "PUT", json }),
  patch: <T>(p: string, json?: unknown) => request<T>(p, { method: "PATCH", json }),
  del: <T>(p: string) => request<T>(p, { method: "DELETE" }),
};

export type StreamHandler = (event: string, data: any) => void;

/** POST that returns a Server-Sent Events stream (fetch-based so we can send a body). */
export async function streamPost(path: string, body: unknown, onEvent: StreamHandler, signal?: AbortSignal): Promise<void> {
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream", ...identityHeaders() },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    const t = await res.text();
    let b: any = t;
    try {
      b = JSON.parse(t);
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, errorMessage(b, res.status));
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of chunk.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (!data.length) continue;
      try {
        onEvent(event, JSON.parse(data.join("\n")));
      } catch {
        onEvent(event, data.join("\n"));
      }
    }
  }
}
