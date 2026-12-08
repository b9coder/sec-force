import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { TooltipProvider } from "@shared/components/ui";
import { ExplorationViewCard } from "@shared/components/exploration/ExplorationViews";
import type { RankedTableView } from "@shared/types";

const row = (rank: number, id: string, name: string, score: number) => ({
  rank, id, name, business_unit: "Insurance", criticality: "critical", environment: "production", internet_facing: rank === 1, score,
  metrics: { open_critical: 6 - rank, aged_90: 3 }, groups: { "Critical/high exposure": score / 2, "Aged and overdue": score / 2 },
  drivers: [{ factor: "open_critical", label: "Open critical vulnerabilities", value: 6 - rank, median: 0, contribution: 20, text: `${6 - rank} open critical vulnerabilities (enterprise median 0)` }],
});

const view: RankedTableView = {
  type: "ranked_table", entity_type: "application", as_of: "2026-12-03", lens: "risk", lens_label: "Security concern",
  lens_description: "Overall security concern.", title: "Top 3 applications across the enterprise: security concern", scope: "across the enterprise",
  population: 100, columns: [{ key: "open_critical", label: "Open critical vulnerabilities", short: "Open critical", format: "int" }, { key: "aged_90", label: "Critical/high open > 90 days", short: "Aged > 90d", format: "int" }],
  factors: [{ key: "open_critical", label: "Open critical vulnerabilities", weight: 0.2 }], groups: ["Critical/high exposure", "Aged and overdue"],
  medians: { open_critical: 0, aged_90: 0 }, rows: [row(1, "APP7", "Advisor API", 82), row(2, "APP1", "Payments Hub", 80), row(3, "APP4", "Trade Workbench", 75)],
  queries: [{ purpose: "Load the application estate", sql: "SELECT 1", rows: 100, status: "ok" }], analysis_steps: [],
};

describe("Exploration ranked table", () => {
  it("drills into a row and compares the selected applications through the chat", () => {
    const onAsk = vi.fn();
    render(
      <TooltipProvider>
        <ExplorationViewCard view={view} onAsk={onAsk} busy={false} />
      </TooltipProvider>,
    );
    expect(screen.getByText(view.title)).toBeInTheDocument();
    expect(screen.getByText("5 open critical vulnerabilities (enterprise median 0)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Payments Hub" }));
    expect(onAsk).toHaveBeenLastCalledWith("Drill into Payments Hub");
    const compare = screen.getByRole("button", { name: /Compare selected/ });
    expect(compare).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Advisor API" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Trade Workbench" }));
    fireEvent.click(screen.getByRole("button", { name: /Compare selected \(2\)/ }));
    expect(onAsk).toHaveBeenLastCalledWith("Compare Advisor API, Trade Workbench and explain why they are considered high risk");
  });
});

describe("Drillable numbers", () => {
  it("opens a ranking cell as the records behind it", () => {
    const onAsk = vi.fn();
    const drill = { id: "application:APP7:open_critical", question: "Show the 5 open critical vulnerabilities of Advisor API", count: 5, noun: "open critical vulnerabilities" };
    const v = { ...view, rows: view.rows.map((r, i) => (i === 0 ? { ...r, drill: { open_critical: drill } } : r)) } as RankedTableView;
    render(
      <TooltipProvider>
        <ExplorationViewCard view={v} onAsk={onAsk} busy={false} />
      </TooltipProvider>,
    );
    fireEvent.click(screen.getByTestId("drill-application:APP7:open_critical"));
    expect(onAsk).toHaveBeenLastCalledWith("Show the 5 open critical vulnerabilities of Advisor API");
    expect(screen.queryByTestId("drill-application:APP1:open_critical")).toBeNull();
  });
});
