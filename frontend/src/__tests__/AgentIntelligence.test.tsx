import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@/components/ui";
import App from "@/App";
import { AnalysisPanel } from "@/components/analysis/AnalysisPanel";
import type { AnalysisSummary } from "@/types";

function wrap(node: React.ReactNode, path = "/") {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider>{node}</TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Agent Intelligence Studio", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } })));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("lists every admin area once, with one name, on the overview and in the sidebar", async () => {
    wrap(<App />, "/admin");
    expect(await screen.findByText("Administration", { selector: "h1" })).toBeInTheDocument();
    const labels = ["Ontology", "Business Glossary", "Metric Registry", "Analytical Catalog", "Playbooks", "Query Registry", "Agent Policies",
      "Output Schemas", "Evaluation & Testing", "Governance", "Prompt Management", "Data Explorer", "Settings"];
    const main = screen.getByRole("main");
    const nav = screen.getByRole("navigation");
    for (const label of labels) {
      expect(within(main).getAllByText(label, { selector: "div" })).toHaveLength(1);
      expect(within(nav).getAllByRole("link", { name: label })).toHaveLength(1);
    }
    for (const dup of ["Ontology Studio", "Playbook Studio", "Analytical Intelligence Catalog"]) expect(screen.queryByText(dup)).not.toBeInTheDocument();
    const hrefs = within(main).getAllByRole("region").flatMap((sec) => within(sec).getAllByRole("link").map((a) => a.getAttribute("href")));
    expect(hrefs).toHaveLength(labels.length);
    expect(new Set(hrefs).size).toBe(hrefs.length);
    expect(within(nav).getByRole("link", { name: "Governance" })).toHaveAttribute("href", "/admin/governance");
  });

  it("sends the old Studio hub to the Admin overview", async () => {
    wrap(<App />, "/admin/studio");
    expect(await screen.findByText("Administration", { selector: "h1" })).toBeInTheDocument();
  });

  it("puts analysis plans in the analyst workspace", async () => {
    wrap(<App />, "/plans");
    const nav = await screen.findByRole("navigation");
    expect(within(nav).getByRole("link", { name: "Analysis Plans" })).toHaveAttribute("href", "/plans");
    expect(await screen.findByText("No plans yet")).toBeInTheDocument();
  });
});

describe("AnalysisPanel", () => {
  const base: AnalysisSummary = {
    category: "descriptive", complexity: "medium", reasons: ["asks to compare"], plan_id: "plan_1", plan_status: "completed",
    terms: [{ name: "Remediation effectiveness", version: 1, matched: "remediation performance", definition: "How well remediation keeps pace" }],
    metrics: [{ key: "remediation_rate", name: "Remediation rate", version: 2 }],
    views: [{ type: "metric_comparison", title: "Remediation rate by owner", metrics: [{ key: "remediation_rate", name: "Remediation rate", version: 2, format: "pct", definition: "Share remediated" }],
      rows: [{ dimension: "Alice", remediation_rate: 0.5 }, { dimension: "Bob", remediation_rate: 0.9 }], observations: ["Alice is an outlier"] }],
    diagnosis: null, report: null, gap: null, versions: {}, output_conformance: [{ item: "x", schema: "metric_comparison", version: 1, ok: true, issues: [] }],
    python_used: false, policy: { role: "analyst", max_queries: 80, max_rows: 5000, allow_adhoc_sql: true },
  };

  it("shows registered metric comparisons with their version", () => {
    wrap(<AnalysisPanel analysis={base} />);
    expect(screen.getByText("Remediation rate by owner")).toBeInTheDocument();
    expect(screen.getAllByText("Remediation rate v2").length).toBeGreaterThan(0);
    expect(screen.getByText("Alice")).toBeInTheDocument();
    expect(screen.getByText("Alice is an outlier")).toBeInTheDocument();
  });

  it("explains a capability gap instead of inventing an answer", () => {
    wrap(<AnalysisPanel analysis={{ ...base, category: "unsupported", views: [], metrics: [], gap: { id: 7, missing: { measure: "return" }, occurrences: 2 } }} />);
    expect(screen.getByText(/capability gap #7/)).toBeInTheDocument();
    expect(screen.getByText(/No metric or SQL was invented/)).toBeInTheDocument();
  });
});
