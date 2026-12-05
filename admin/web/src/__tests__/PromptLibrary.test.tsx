import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import { PromptLauncher } from "@shared/components/prompts/PromptLauncher";
import App from "@/App";
import { resolvePromptText, validateValues } from "@shared/lib/prompts";
import type { PromptItem } from "@shared/types";

const base: Omit<PromptItem, "id" | "key" | "title" | "text"> = {
  description: "", domain: "cross_domain", domain_label: "Cross-Domain Intelligence", category: "Risk ranking", tags: [], icon: null, status: "published",
  visibility: "organization", audience_roles: [], is_featured: true, featured_order: 1, is_active: true, published_at: null, execution_type: "descriptive",
  execution_type_label: "Descriptive Analysis", default_time_window: null, default_filters: {}, expected_outcome: "", variables: [], capability_ids: [],
  version: 1, owner: "content", approval_status: "approved", created_by: "seed", updated_by: "seed", is_favorite: false,
};
const mk = (id: string, text: string, extra: Partial<PromptItem> = {}): PromptItem => ({ ...base, id, key: id, title: `Title ${id}`, text, ...extra });

const FEATURED = [
  mk("p1", "Show me the top four applications with the highest security concerns"),
  mk("p2", "Show me the top applications across the enterprise that are not getting remediated", { domain: "vulnerability", domain_label: "Vulnerability Management" }),
  mk("p3", "Are there security incidents connected to vulnerable servers?"),
  mk("p4", "Which vendors support critical business services and have deteriorating risk?", { domain: "third_party", domain_label: "Third-Party Risk" }),
];
const VAR_PROMPT = mk("pv", "Analyze the security posture of {{application_name}} over the last {{time_period}}.", {
  title: "Analyze application security posture", is_featured: false,
  variables: [
    { name: "application_name", label: "Application", type: "text", required: true },
    { name: "time_period", label: "Time period", type: "select", required: true, default: "90 days", options: ["30 days", "90 days"] },
  ],
});

type Call = { url: string; method: string; body: any };
let calls: Call[];
let favorites: Set<string>;
let failFavorite: boolean;

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function fakeApi() {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const all = [...FEATURED, VAR_PROMPT].map((p) => ({ ...p, is_favorite: favorites.has(p.id) }));
    const fav = url.match(/\/api\/prompts\/(\w+)\/favorite$/);
    if (fav) {
      if (failFavorite) return json({ detail: "database unavailable" }, 500);
      method === "POST" ? favorites.add(fav[1]) : favorites.delete(fav[1]);
      return json({ prompt_id: fav[1], is_favorite: method === "POST" });
    }
    if (url.startsWith("/api/prompts/featured")) return json({ items: all.filter((p) => p.is_featured), limit: 6, default_tab: "featured" });
    if (url.startsWith("/api/prompts/favorites")) return json({ items: all.filter((p) => favorites.has(p.id)) });
    if (url.startsWith("/api/prompts/library")) return json({ items: all, total: all.length, page: 1, page_size: 12, pages: 1 });
    if (url.startsWith("/api/prompts/domains")) return json([{ key: "cross_domain", label: "Cross-Domain Intelligence", count: 3 }, { key: "vulnerability", label: "Vulnerability Management", count: 1 }]);
    if (url.startsWith("/api/prompts/categories")) return json([{ key: "Risk ranking", label: "Risk ranking", count: 5 }]);
    if (url === "/api/chat/conversations" && method === "POST") return json({ id: "conv_new", title: "New conversation", created_at: new Date().toISOString(), messages: [] }, 201);
    if (url.includes("/execute")) return new Response('event: open\ndata: {}\n\nevent: done\ndata: {}\n\n', { status: 200, headers: { "Content-Type": "text/event-stream" } });
    if (url.startsWith("/api/chat/conversations/")) return json({ id: "conv_new", title: "x", created_at: new Date().toISOString(), messages: [] });
    return json([]);
  });
}

function wrap(ui: React.ReactNode, path = "/") {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider>{ui}</TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  calls = [];
  favorites = new Set();
  failFavorite = false;
  localStorage.clear();
  vi.stubGlobal("fetch", fakeApi());
});
afterEach(() => vi.unstubAllGlobals());

describe("Chat integration", () => {

  it("adds Prompt Management to the admin portal", async () => {
    wrap(<App />, "/admin");
    const nav = await screen.findByRole("navigation");
    expect(within(nav).getByRole("link", { name: "Prompt Management" })).toHaveAttribute("href", "/admin/prompts");
  });
});

