import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import { InsightCard } from "@shared/components/insights/InsightCard";
import type { Insight } from "@shared/types";

const insight: Insight = {
  id: "ins_1", capability_id: "VM-001", capability_name: "Remediation Effectiveness", domain: "vulnerability", title: "18 applications are not remediating",
  summary: "Onboarding Portal remediated 0%.", severity: "high", affected_entities: [{ type: "application", id: "APP013", name: "Onboarding Portal", metrics: { remediation_rate: 0 } }],
  metrics: [{ label: "Open backlog", value: 164, format: "int", baseline: 3, baseline_label: "Peer median" }], trend: null,
  evidence: { columns: ["application_id"], rows: [{ application_id: "APP013" }], row_count: 1, calculations: [] }, recommended_action: "Escalate to owners",
  methodology: "Window comparison", scores: { confidence: 0.9 }, priority: 66, confidence: 0.92, confidence_label: "high", classification: "confirmed",
  hypotheses: ["Team capacity"], relationships: [], sql: [], data_sources: ["secdata.applications"], how_discovered: "Capability VM-001",
};

describe("InsightCard", () => {
  it("renders severity, classification, metrics and feedback controls", () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <TooltipProvider>
            <InsightCard insight={insight} />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText("18 applications are not remediating")).toBeInTheDocument();
    expect(screen.getByText("Confirmed signal")).toBeInTheDocument();
    expect(screen.getByText("164")).toBeInTheDocument();
    expect(screen.getByText(/Escalate to owners/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Needs investigation/ })).toBeInTheDocument();
    // feedback is icon-only: the label is the accessible name and the hover tooltip, not visible text
    expect(screen.queryByText("Needs investigation")).not.toBeInTheDocument();
    expect(screen.queryByText("Was this signal helpful?")).not.toBeInTheDocument();
    expect(screen.queryByTestId("insight-details")).not.toBeInTheDocument();
    // the detail sections sit inside one collapsed "Evidence and details" panel
    expect(screen.queryByText("Possible explanations (hypotheses)")).not.toBeInTheDocument();
    expect(screen.getByText("(1 entity · 1 evidence row · 1 hypothesis)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Evidence and details/ }));
    expect(screen.getByText("Possible explanations (hypotheses)")).toBeInTheDocument();
  });
});
