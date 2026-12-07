import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import { InsightCard } from "@shared/components/insights/InsightCard";
import type { Insight } from "@shared/types";

const wrap = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <TooltipProvider>{ui}</TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

const base = {
  capability_name: "x", domain: "vulnerability", severity: "high", affected_entities: [], metrics: [], trend: null,
  evidence: { columns: ["a"], rows: [{ a: 1 }], row_count: 1, calculations: [] }, methodology: "m", scores: {}, priority: 60, confidence: 0.9,
  confidence_label: "high", classification: "confirmed", hypotheses: [], relationships: [], sql: [], data_sources: [], how_discovered: "x",
};

describe("Analytical perspectives on signal cards", () => {
  it("shows a prediction with its interval, horizon, method, backtest and uncertainty", () => {
    const sig = {
      ...base, capability_id: "VM-022", title: "5 applications are likely to miss SLAs", summary: "s", recommended_action: "Review", analytics_type: "predictive",
      prediction: {
        kind: "probability", validated: true, horizon: "next 30 days", target_date: "2027-01-02", interval_level: 0.8, method: "Kaplan-Meier time-to-fix survival by severity",
        estimate_label: "Expected SLA breaches", uncertainty: "80% interval: the actual value is expected to fall inside it about 8 times in 10.",
        backtest: { as_of: "2026-09-03", items: 41, brier: 0.177, base_rate_brier: 0.285, skill: 0.38, predicted_breaches: 25.9, actual_breaches: 24, passed: true },
        items: [{ id: "APP015", name: "Customer Processor", estimate: 3.51, low: 2.72, high: 4, current: 4, unit: "breaches" }],
      },
    } as unknown as Insight;
    wrap(<InsightCard insight={sig} />);
    expect(screen.getByTestId("analytics-type")).toHaveTextContent("Predictive");
    const p = screen.getByTestId("prediction");
    expect(p).toHaveTextContent("Horizon: next 30 days (to 2027-01-02)");
    expect(p).toHaveTextContent("Validated by backtest");
    expect(within(p).getByText("Customer Processor")).toBeInTheDocument();
    expect(p).toHaveTextContent("2.7 – 4 breaches");
    expect(p).toHaveTextContent("Brier 0.177 vs 0.285 for the base rate");
    expect(p).toHaveTextContent(/Uncertainty: 80% interval/);
  });

  it("shows ranked recommendations with why, evidence and constraints, and marks complementary outcomes", () => {
    const sig = {
      ...base, capability_id: "VM-029", title: "Unblock these 8 servers first", summary: "s", recommended_action: "Schedule a window", analytics_type: "prescriptive", complementary: true,
      recommendation: {
        basis: "Blocked tickets grouped by server", expected_impact: "These 8 maintenance windows release 23 blocked fixes.", constraints: ["Windows need change approval"],
        actions: [{ rank: 1, target: "pro-db-0077", action: "Window 1: patch pro-db-0077", why: "releases 4 blocked fixes on 3 applications", constraints: "needs a maintenance window agreed with 2 teams", evidence: { items: 4, blocked_days: 258 }, impact: "releases 12% of the blocked risk" }],
      },
    } as unknown as Insight;
    wrap(<InsightCard insight={sig} />);
    expect(screen.getByTestId("analytics-type")).toHaveTextContent("Prescriptive");
    expect(screen.getByText("Also worth knowing")).toBeInTheDocument();
    const r = screen.getByTestId("recommendation");
    expect(r).toHaveTextContent("Window 1: patch pro-db-0077");
    expect(r).toHaveTextContent("Why: releases 4 blocked fixes");
    expect(r).toHaveTextContent("Constraint: needs a maintenance window agreed with 2 teams");
    expect(r).toHaveTextContent("blocked days: 258");
    expect(r).toHaveTextContent("These 8 maintenance windows release 23 blocked fixes.");
    // the generic recommended-action box gives way to the ranked actions
    expect(screen.queryByText(/Recommended action:/)).not.toBeInTheDocument();
  });
});
