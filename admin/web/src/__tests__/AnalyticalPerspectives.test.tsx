import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import CatalogPage from "@/pages/IntelligenceCatalog/CatalogPage";
import { PerspectiveCards } from "@/pages/IntelligenceCatalog/PerspectiveCards";
import type { Capability } from "@shared/types";

const cap = (id: string, name: string, analytics_type: string, analytics_perspectives: string[]) =>
  ({ id, name, domain: "vulnerability", description: "", keywords: [], status: "active", version: 1, playbook_key: "p", analytics_type, analytics_perspectives }) as unknown as Capability;
const CAPS = [
  cap("VM-001", "Remediation Effectiveness", "descriptive", ["descriptive", "diagnostic"]),
  cap("VM-014", "Remediation Bottlenecks", "diagnostic", ["diagnostic"]),
  cap("VM-022", "SLA Breach Prediction", "predictive", ["predictive", "prescriptive"]),
  cap("VM-026", "Risk-Based Remediation Prioritization", "prescriptive", ["prescriptive", "descriptive"]),
];

const wrap = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <TooltipProvider>
          <Routes><Route path="*" element={ui} /></Routes>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("Analytical perspectives in the catalog", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(String(url).includes("/api/capabilities") ? CAPS : []), { status: 200, headers: { "Content-Type": "application/json" } })));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows the type of every capability and filters by the four perspectives, secondary ones included", async () => {
    wrap(<CatalogPage />);
    expect(await screen.findByText("SLA Breach Prediction")).toBeInTheDocument();
    const filters = screen.getByRole("group", { name: "Analytical perspective" });
    expect(within(filters).getByRole("button", { name: /Predictive 1/ })).toBeInTheDocument();
    expect(within(filters).getByRole("button", { name: /Diagnostic 2/ })).toBeInTheDocument();
    fireEvent.click(within(filters).getByRole("button", { name: /Prescriptive/ }));
    expect(screen.getByText("SLA Breach Prediction")).toBeInTheDocument(); // supports prescriptive
    expect(screen.getByText("Risk-Based Remediation Prioritization")).toBeInTheDocument();
    expect(screen.queryByText("Remediation Bottlenecks")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.getByText("Remediation Bottlenecks")).toBeInTheDocument();
  });

  it("lets the user inspect methodology, requirements, outputs, limitations and follow-ups", () => {
    const c = {
      ...CAPS[2], methodology: "Kaplan-Meier survival, backtested", detection_criteria: "Brier skill above 0", required_entities: ["application"], required_relationships: [],
      required_metrics: ["sla_breach_rate"], history_requirements: { min_history_days: 180, granularity: "per vulnerability", windows: [30, 90] },
      business_questions: ["Which applications are likely to miss SLAs in the next 30 days?"], limitations: ["Assumes fix times stay like the recent past"],
      confidence_requirements: ["At least 20 findings in the backtest"], follow_ups: ["VM-026"], expected_output: { entity: "application", outputs: ["expected breaches with 80% interval"] },
      validation_criteria: ["Brier score below the base rate"], recommended_actions: [],
    } as unknown as Capability;
    wrap(<PerspectiveCards capability={c} />);
    const cards = screen.getByTestId("perspective-cards");
    expect(cards).toHaveTextContent("What is likely to happen?");
    expect(cards).toHaveTextContent("Reported only when the method passed a backtest");
    expect(cards).toHaveTextContent("180 days, per vulnerability; windows 30d, 90d");
    expect(cards).toHaveTextContent("Prediction criteria");
    expect(cards).toHaveTextContent("expected breaches with 80% interval");
    expect(cards).toHaveTextContent("Assumes fix times stay like the recent past");
    expect(screen.getByRole("link", { name: "VM-026" })).toHaveAttribute("href", "/admin/catalog/VM-026");
  });
});
