import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { TooltipProvider } from "@shared/components/ui";
import { ExplorationViewCard } from "@shared/components/exploration/ExplorationViews";
import { SecurityContextPanel } from "@shared/components/context/SecurityContext";
import type { RankedTableView, SecurityContextBlock } from "@shared/types";

const block: SecurityContextBlock = {
  items: [
    { key: "vm.criteria.critical_application", name: "Critical Application criteria", version: 2, category: "classification_criteria", category_label: "Classification Criteria",
      domain: "vulnerability", entity: "application", classification: "critical_application", definition: "Applications meeting any of these are critical.",
      conditions_text: "any of: criticality = critical; security_designation = critical", effect: null, sample: true, why_selected: ["about application"],
      used_for: ["classification"], status: "partially_applied", notes: ["security_designation is not in the data"] },
    { key: "vm.rule.critical_on_exposed_critical", name: "Open critical vulnerabilities on exposed critical applications", version: 1, category: "risk_prioritization",
      category_label: "Risk and Prioritization Rules", domain: "vulnerability", entity: "vulnerability", classification: null, definition: "Raise priority.",
      conditions_text: null, effect: "elevate_priority", sample: true, why_selected: ["ranking"], used_for: ["ranking"], status: "applied", notes: [] },
    { key: "vm.policy.valid_exception", name: "Valid risk exception", version: 1, category: "policy_exception", category_label: "Policies and Exceptions",
      domain: "vulnerability", entity: "risk_exception", classification: null, definition: "An exception needs an owner.", conditions_text: null, effect: "require",
      sample: true, why_selected: ["needed by policy"], used_for: [], status: "not_evaluable", notes: [] },
  ],
  missing_data: [{ what: "risk exception (not mapped in the ontology)", needed_by: ["Valid risk exception v1"] }],
  facts: [{ text: "Technical severity is never lowered by application context.", source: "Severity stays visible v1" }],
  signals: [{ text: "2 applications show deteriorating remediation (potential signal).", source: "Deteriorating remediation v1" }],
  samples_in_use: 3,
};

describe("Security context in answers", () => {
  it("lists the definitions used with versions, how each was applied, and the missing data", () => {
    render(<TooltipProvider><SecurityContextPanel block={block} defaultOpen /></TooltipProvider>);
    expect(screen.getByText("Security context used")).toBeInTheDocument();
    expect(screen.getByText("(2 applied · 3 selected)")).toBeInTheDocument();
    expect(screen.getByText("Critical Application criteria")).toBeInTheDocument();
    expect(screen.getByText("partly applied")).toBeInTheDocument();
    expect(screen.getByText("not evaluable")).toBeInTheDocument();
    expect(screen.getByText(/Missing data \(not assumed\)/)).toBeInTheDocument();
    expect(screen.getByText(/risk exception \(not mapped in the ontology\)/)).toBeInTheDocument();
    expect(screen.getByText(/deteriorating remediation \(potential signal\)/)).toBeInTheDocument();
    expect(screen.getByText(/not enterprise policy/)).toBeInTheDocument();
  });

  it("renders nothing without published context", () => {
    const { container } = render(<SecurityContextPanel block={{ ...block, items: [] }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows classifications, priority points and the base score on ranked rows", () => {
    const view: RankedTableView = {
      type: "ranked_table", entity_type: "application", as_of: "2026-12-03", lens: "risk", lens_label: "Security concern", lens_description: "Overall.",
      title: "Top applications", scope: "across the enterprise", population: 10, columns: [], factors: [], groups: [], medians: {},
      rows: [{
        rank: 1, id: "APP1", name: "Policy Tracker", business_unit: "Ops", criticality: "high", environment: "production", internet_facing: true, score: 72, base_score: 62,
        metrics: {}, groups: {}, drivers: [],
        context_adjustments: [{ key: "vm.rule.critical_on_exposed_critical", name: "Open critical vulnerabilities on exposed critical applications", version: 1, points: 10, count: 2, text: "2 open critical vulnerabilities on an exposed critical application" }],
        context: {
          classifications: [
            { label: "critical_application", term: "Critical Application", value: "yes", basis: ["data_classification in restricted"], partial: true, source: "Critical Application criteria v2", key: "vm.criteria.critical_application" },
            { label: "internet_facing", term: "Internet-Facing Application", value: "not determined", basis: [], partial: false, source: "Internet-facing criteria v1", key: "vm.criteria.internet_facing" },
          ],
          records: [], signals: [], potential_priority: [],
        },
      }],
      queries: [], analysis_steps: [], security_context: block,
    };
    render(<TooltipProvider><ExplorationViewCard view={view} onAsk={vi.fn()} busy={false} /></TooltipProvider>);
    expect(screen.getAllByTestId("context-chip")).toHaveLength(2);
    expect(screen.getByText("Critical Application")).toBeInTheDocument();
    expect(screen.getByText("Internet-Facing Application")).toBeInTheDocument();
    expect(screen.getByText("+10 priority")).toBeInTheDocument();
    expect(screen.getByText("62 → 72")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Security context used"));
    expect(screen.getByText("Open critical vulnerabilities on exposed critical applications")).toBeInTheDocument();
  });
});
