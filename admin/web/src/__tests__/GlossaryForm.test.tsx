import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import App from "@/App";

const TERM = {
  id: 7, kind: "glossary_term", key: "aging_vulnerability", version: 2, name: "Aging vulnerability", domain: "vulnerability",
  description: "An open vulnerability detected more than 90 days ago.", status: "draft", owner: "VM SME team", created_by: "sme", change_note: "",
  spec: { definition: "An open vulnerability detected more than 90 days ago.", synonyms: ["aged vulnerability", "stale vulnerabilities"],
    related_metrics: ["vulnerability_aging_days"], related_entities: ["vulnerability"] },
  validation: {}, last_test: {}, approved_by: null, approved_at: null, published_at: null, created_at: null, updated_at: "2026-12-05T10:00:00Z", published_version: 1,
};
const json = (x: any) => new Response(JSON.stringify(x), { status: 200, headers: { "Content-Type": "application/json" } });

describe("Business glossary form", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    fetchMock = vi.fn(async (input: any, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/studio/overview")) return json({ identity: { user: "sme", role: "admin", roles: ["admin"] }, kinds: [], review_queue: [], recent_activity: [] });
      if (url.includes("/api/studio/metric")) return json([{ ...TERM, kind: "metric", key: "vulnerability_aging_days", name: "Vulnerability aging (days)" }, { ...TERM, kind: "metric", key: "remediation_rate", name: "Remediation rate" }]);
      if (url.includes("/api/ontology/entities")) return json([{ key: "vulnerability", name: "Vulnerability", domain: "vulnerability" }, { key: "application", name: "Application", domain: "vulnerability" }]);
      if (url.includes("/versions/2") && init?.method === "PUT") return json(TERM);
      if (url.includes("/api/studio/glossary_term/aging_vulnerability"))
        return json({ kind: "glossary_term", key: TERM.key, latest: TERM, published: { ...TERM, version: 1, status: "published" }, versions: [TERM], audit: [], dependencies: { uses: {}, used_by: {} } });
      return json([]);
    });
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("edits synonyms, related metrics and related entities without JSON, and saves them", async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={["/admin/studio/glossary_term/aging_vulnerability"]}>
          <TooltipProvider><App /></TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const form = await screen.findByTestId("glossary-form");
    expect(within(form).getByText("aged vulnerability")).toBeInTheDocument();
    // add a synonym
    const syn = within(form).getByLabelText("Synonyms");
    fireEvent.change(syn, { target: { value: "old vulnerabilities" } });
    fireEvent.keyDown(syn, { key: "Enter" });
    // remove one
    fireEvent.click(within(form).getByRole("button", { name: "Remove stale vulnerabilities" }));
    // related metrics come from the Metric Registry
    await waitFor(() => expect(within(form).getByText("Vulnerability aging (days)")).toBeInTheDocument());
    const metric = within(form).getByLabelText("Related metrics");
    fireEvent.change(metric, { target: { value: "remediation" } });
    fireEvent.mouseDown(await screen.findByRole("option", { name: /Remediation rate/ }));
    // free text that is not a metric is not added
    fireEvent.change(metric, { target: { value: "made_up_metric" } });
    fireEvent.keyDown(metric, { key: "Enter" });
    // related entities come from the ontology
    const ent = within(form).getByLabelText("Related entities");
    fireEvent.change(ent, { target: { value: "appl" } });
    fireEvent.keyDown(ent, { key: "Enter" });

    fireEvent.click(screen.getByRole("button", { name: /Save/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => i?.method === "PUT")).toBe(true));
    const [, init] = fetchMock.mock.calls.find(([, i]) => i?.method === "PUT")!;
    const spec = JSON.parse(String(init!.body)).spec;
    expect(spec.synonyms).toEqual(["aged vulnerability", "old vulnerabilities"]);
    expect(spec.related_metrics).toEqual(["vulnerability_aging_days", "remediation_rate"]);
    expect(spec.related_entities).toEqual(["vulnerability", "application"]);
    expect(spec.definition).toBe(TERM.spec.definition);
  });
});
