import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import App from "@/App";

function renderAt(path: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider>
          <App />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const META = {
  agent: "security-knowledge-manager", starters: ["Help me define what constitutes a critical application"], llm: { provider: "mock", model: "km-deterministic-1", live: false },
  components: [], tools: [], actor: { user: "sme.alice", role: "admin", can_author: true, can_approve: true }, agent_scopes: ["author", "read", "submit", "validate"], human_only: ["approve", "publish", "rollback"],
};
const ITEM_SC = {
  id: 2, seq: 1, component: "security_context", target_kind: "security_context", kind_label: "Security context definition", target_key: "vm.criteria.critical_application_2",
  action: "create", status: "valid", title: "Create security context: Critical Application", reason: "The definition you asked for.", depends_on: ["application"],
  proposed: { name: "Critical Application", domain: "vulnerability", description: "Applications the business relies on.", spec: { category: "classification_criteria", conditions: { match: "any", rules: [{ attribute: "criticality", operator: "eq", value: "critical" }] } } },
  provenance: { conditions: "user", classification: "agent: label from the term" }, base_version: null, artifact_version: 1, error: null, registry_kind: "security_context",
  validation: { ok: true, at: "2026-12-05T10:00:00Z", summary: { errors: 0, warnings: 1 }, findings: [{ dimension: "semantic_conflict", severity: "warning", code: "equivalent_definition", message: "'Critical application' already defines this concept the same way", guidance: "Align the glossary.", options: [{ action: "extend_existing", label: "Extend 'Critical application'" }], related: [{ kind: "glossary_term", key: "critical_application", name: "Critical application", status: "published" }] }] },
  existing: null,
};
const ITEM_ENT = { ...ITEM_SC, id: 1, seq: 0, component: "ontology", target_kind: "ontology_entity", kind_label: "Ontology entity", target_key: "application", action: "verify", status: "verified",
  title: "Validate entity application", reason: "The definition applies to applications.", depends_on: [], proposed: {}, provenance: {}, artifact_version: null, registry_kind: null, validation: { ok: true, at: "x", summary: { errors: 0, warnings: 0 }, findings: [] } };
const CS = {
  id: "cs_1", session_id: "kms_1", title: "Create security context: Critical Application", objective: "", domain: "vulnerability", status: "valid", created_by: "sme.alice",
  submitted_by: null, approved_by: null, published_by: null, validation: { ok: true, errors: 0, warnings: 1 }, history: [{ at: "2026-12-05T10:00:00Z", actor: "sme.alice", role: "sme", action: "draft", from: "proposed", to: "drafted" }],
  items: [ITEM_ENT, ITEM_SC], graph: { nodes: [{ id: "application", item_id: 1, kind: "ontology_entity", component: "ontology", action: "verify", status: "verified", label: "Application" }, { id: "vm.criteria.critical_application_2", item_id: 2, kind: "security_context", component: "security_context", action: "create", status: "valid", label: "Critical Application" }], edges: [{ from: "application", to: "vm.criteria.critical_application_2" }], order: ["application", "vm.criteria.critical_application_2"] },
  created_at: null, updated_at: null,
};
const ASSISTANT = {
  id: "kmm_2", role: "assistant", content: "**Change set cs_1: I drafted 1 change(s):**\n- Create security context definition **Critical Application**", created_at: null,
  meta: { status: "drafted", intent: { operation: "create", components: ["security_context"], subject: "Critical Application" }, suggestions: [{ label: "Submit for approval", message: "Submit it for approval" }],
    steps: [{ node: "understand_intent", title: "Understand and decompose the request", summary: "create · Security Context", ms: 3 }], trace: [{ tool: "search_knowledge_registry", scope: "read" }, { tool: "create_draft_record", scope: "author" }], change_set_id: "cs_1" },
};

let sessionState: any;
function reply(url: string, init?: RequestInit) {
  const body = (x: any, status = 200) => new Response(JSON.stringify(x), { status, headers: { "Content-Type": "application/json" } });
  const method = init?.method ?? "GET";
  if (url.endsWith("/api/studio/overview")) return body({ identity: { user: "sme.alice", role: "admin", can_author: true, can_approve: true, roles: ["admin", "sme", "approver"] }, kinds: [], review_queue: [], recent_activity: [] });
  if (url.endsWith("/api/knowledge-manager/meta")) return body(META);
  if (url.endsWith("/api/knowledge-manager/sessions") && method === "POST") { sessionState = { id: "kms_1", title: "New knowledge session", owner: "sme.alice", domain: null, status: "active", state: {}, messages: [], change_set: null, created_at: null, updated_at: null }; return body(sessionState, 201); }
  if (url.endsWith("/api/knowledge-manager/sessions")) return body(sessionState ? [sessionState] : []);
  if (url.endsWith("/api/knowledge-manager/sessions/kms_1/messages") && method === "POST") {
    const text = JSON.parse(String(init?.body)).message;
    sessionState = { ...sessionState, title: text, state: { change_set_id: "cs_1" }, messages: [{ id: "kmm_1", role: "user", content: text, meta: {}, created_at: null }, ASSISTANT], change_set: CS };
    return body({ message: ASSISTANT, change_set: CS, session: sessionState });
  }
  if (url.endsWith("/api/knowledge-manager/sessions/kms_1")) return body(sessionState);
  if (url.endsWith("/api/knowledge-manager/change-sets/cs_1/submit") && method === "POST") { sessionState = { ...sessionState, change_set: { ...CS, status: "submitted", submitted_by: "sme.alice" } }; return body(sessionState.change_set); }
  if (url.includes("/api/knowledge-manager/records/")) return body({ record: {}, dependencies: { uses: [], used_by: [] }, history: { versions: [{ version: 1, status: "draft", created_by: "sme.alice" }], audit: [] } });
  return body([]);
}

describe("AI Knowledge Manager", () => {
  beforeEach(() => {
    sessionState = null;
    localStorage.clear();
    vi.stubGlobal("fetch", vi.fn(async (input: any, init?: RequestInit) => reply(String(input), init)));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("is the first Admin portal area", async () => {
    renderAt("/admin");
    const links = await screen.findAllByRole("link", { name: /AI Knowledge Manager/ });
    expect(links[0]).toHaveAttribute("href", "/admin/knowledge-manager");
  });

  it("runs a conversation and shows the change plan, preview with provenance, validation and governance", async () => {
    renderAt("/admin/knowledge-manager");
    expect(await screen.findByRole("heading", { name: "AI Knowledge Manager" })).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Help me define what constitutes a critical application" }));

    expect(await screen.findByText(/I drafted 1 change/)).toBeInTheDocument();
    const plan = await screen.findByTestId("change-plan");
    expect(within(plan).getAllByText("Critical Application").length).toBeGreaterThan(0);
    expect(within(plan).getByText("Validated")).toBeInTheDocument(); // the reused entity is checked, not recreated
    expect(screen.getByTestId("dependency-graph")).toBeInTheDocument();

    // suggested next step and the work trace (tools the agent used)
    expect(screen.getByRole("button", { name: "Submit for approval" })).toBeInTheDocument();
    fireEvent.click(screen.getByText(/How I worked this out/));
    expect(within(screen.getByTestId("work-trace")).getByText("create_draft_record")).toBeInTheDocument();

    // preview: editable, with provenance
    fireEvent.click(within(plan).getAllByRole("button").find((b) => b.textContent?.includes("Critical Application"))!);
    const preview = await screen.findByTestId("knowledge-preview");
    expect(within(preview).getByDisplayValue("Critical Application")).toBeInTheDocument();
    expect(within(preview).getByText(/conditions: from you/)).toBeInTheDocument();
    expect(within(preview).getByText(/classification: agent recommendation/)).toBeInTheDocument();

    // validation: grouped by dimension with guidance and options
    fireEvent.mouseDown(screen.getByRole("tab", { name: /Validation/ }));
    fireEvent.click(screen.getByRole("tab", { name: /Validation/ }));
    const val = await screen.findByTestId("validation-panel");
    expect(within(val).getByText(/already defines this concept the same way/)).toBeInTheDocument();
    expect(within(val).getByRole("button", { name: "Extend 'Critical application'" })).toBeInTheDocument();

    // governance: submit is a person's action
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Governance" }));
    fireEvent.click(screen.getByRole("tab", { name: "Governance" }));
    const gov = await screen.findByTestId("governance-panel");
    fireEvent.click(within(gov).getByRole("button", { name: "Submit for approval" }));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([u, i]) => String(u).endsWith("/change-sets/cs_1/submit") && i?.method === "POST")).toBe(true));
  });
});
