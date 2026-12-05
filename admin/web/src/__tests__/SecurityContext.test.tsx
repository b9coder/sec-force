import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import App from "@/App";

function Where() {
  const { pathname } = useLocation();
  return <div data-testid="path">{pathname}</div>;
}
function renderAt(path: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider>
          <App />
          <Where />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const META = {
  categories: [
    { key: "security_definition", label: "Security Definitions", help: "The meaning of a security term." },
    { key: "classification_criteria", label: "Classification Criteria", help: "Conditions used to classify." },
  ],
  operators: [{ key: "eq", label: "equals", needs_value: true }, { key: "is_true", label: "is true", needs_value: false }],
  effects: [{ key: "elevate_priority", label: "Raise remediation priority" }],
  metric_refs: ["estate_median"],
  entities: [{ key: "application", name: "Application", domain: "vulnerability", attributes: [{ name: "criticality", type: "string", description: "" }, { name: "internet_facing", type: "boolean", description: "" }], related: ["business_service"] }],
  classifications: [{ label: "critical_application", term: "Critical Application", entity: "application", key: "vm.criteria.critical_application", status: "in_review" }],
  domains: [{ key: "vulnerability", name: "Vulnerability Management" }],
};
const ITEM = {
  id: 1, kind: "security_context", key: "vm.criteria.internet_facing", version: 1, name: "Internet-Facing Application criteria", domain: "vulnerability",
  description: "Exposure.", status: "in_review", owner: "VM SME team", created_by: "domain-pack", change_note: "Sample content, pending SME approval",
  spec: { category: "classification_criteria", definition: "Reachable from the internet.", applies_to: { entity: "application" }, sample: true,
    classification: { label: "internet_facing", term: "Internet-Facing Application" }, conditions: { match: "any", rules: [{ attribute: "internet_facing", operator: "is_true" }, { attribute: "exposure_zone", operator: "eq", value: "dmz" }] } },
  validation: { ok: true, warnings: ["Sample content"], at: "2026-12-03T10:00:00Z" }, last_test: {}, approved_by: null, approved_at: null, published_at: null,
  created_at: "2026-12-03T10:00:00Z", updated_at: "2026-12-03T10:00:00Z", published_version: null, effective_from: null, effective_to: null,
};
const OVERVIEW = { categories: [{ key: "security_definition", label: "Security Definitions", total: 0, statuses: {} }, { key: "classification_criteria", label: "Classification Criteria", total: 1, statuses: { in_review: 1 } }],
  total: 1, in_use_by_agents: 0, pending_approval: 1, samples: 1 };

function reply(url: string, init?: RequestInit) {
  const body = (x: any) => new Response(JSON.stringify(x), { status: 200, headers: { "Content-Type": "application/json" } });
  if (url.endsWith("/api/studio/overview")) return body({ identity: { user: "sme", role: "admin", can_author: true, can_approve: true, roles: ["admin", "sme", "approver"] }, kinds: [], review_queue: [], recent_activity: [] });
  if (url.includes("/api/studio/context/meta")) return body(META);
  if (url.includes("/api/studio/context/overview")) return body(OVERVIEW);
  if (url.includes("/api/studio/context/preview")) return body({ question: "q", domains: ["vulnerability"], entities: ["application"], considered: 0, excluded_by_domain: 0, selected: [] });
  if (url.includes("/versions/1/approve") && init?.method === "POST") return body({ ...ITEM, status: "approved" });
  if (/\/api\/studio\/security_context\/vm\.criteria\.internet_facing/.test(url)) return body({ kind: "security_context", key: ITEM.key, latest: ITEM, published: null, versions: [ITEM], audit: [], dependencies: { uses: {}, used_by: {} } });
  if (url.includes("/api/studio/security_context")) return body([ITEM]);
  return body([]);
}

describe("Security Context Management", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    fetchMock = vi.fn(async (input: any, init?: RequestInit) => reply(String(input), init));
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("is an admin area listing definitions by category, with sample content flagged as pending approval", async () => {
    renderAt("/admin/security-context");
    expect(await screen.findByRole("heading", { name: "Security Context Management" })).toBeInTheDocument();
    expect(within(screen.getByRole("navigation")).getByRole("link", { name: "Security Context Management" })).toBeInTheDocument();
    expect(await screen.findByText("Internet-Facing Application criteria")).toBeInTheDocument();
    expect(screen.getByText(/sample content pending SME approval/)).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Classification Criteria \(1\)/ })).toBeInTheDocument();
    expect(screen.getByText("In use by agents")).toBeInTheDocument();
  });

  it("edits structured conditions, flags attributes missing from the data and approves through the lifecycle", async () => {
    renderAt("/admin/security-context/vm.criteria.internet_facing");
    expect(await screen.findByText("v1 · Internet-Facing Application criteria")).toBeInTheDocument();
    expect(screen.getByText("sample, pending SME approval")).toBeInTheDocument();
    expect(screen.getAllByTestId("condition-rule")).toHaveLength(2);
    expect(screen.getByText("not in the data: reported as missing")).toBeInTheDocument();
    // every field explains itself: an info icon with what the field means and what to enter
    expect(screen.getByRole("button", { name: "About Applicable entity" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "About Effective to" })).toBeInTheDocument();
    expect(screen.getAllByTestId("field-info").length).toBeGreaterThanOrEqual(15);
    fireEvent.click(screen.getByRole("button", { name: /Approve/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/versions/1/approve") && i?.method === "POST")).toBe(true));
  });

  it("sends generic registry links to the module", async () => {
    renderAt("/admin/studio/security_context/vm.criteria.internet_facing");
    await waitFor(() => expect(screen.getByTestId("path")).toHaveTextContent("/admin/security-context/vm.criteria.internet_facing"));
  });
});
