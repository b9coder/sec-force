import { describe, expect, it } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { ExecutionTrailView } from "@shared/components/analysis/ExecutionTrail";
import type { ExecutionTrail } from "@shared/types";

const node = (n: string, title: string, extra: object = {}) => ({ node: n, title, summary: `${title} done`, status: "ok", duration_ms: 3, details: {}, queries: [], ...extra });
const trail: ExecutionTrail = {
  investigation_id: "inv_1", question: "Which applications are not remediating?", status: "completed",
  totals: { nodes: 6, queries: 2, python_steps: 1, sandbox_runs: 0, capabilities: 1, signals: 1, duration_ms: 1200 },
  functions: { filter_criteria: { name: "filter_criteria", description: "Filter rows", kind: "python", module: "secforce_agent.analytics.functions", source: "def filter_criteria(ctx):\n    return 1\n" } },
  stages: [
    { key: "understand", title: "Understand the question", description: "", status: "ok", duration_ms: 5, nodes: [node("understand", "Understand the request")] },
    { key: "domain", title: "Identify the domain", description: "", status: "ok", duration_ms: 2, nodes: [node("identify_domain", "Identify InfoSec domain")],
      highlights: { domains: ["Vulnerability Management"], mode: "single", reason: "Narrowest relevant domain", not_used: ["SOC"] } },
    { key: "capabilities", title: "Select analytical capabilities", description: "", status: "ok", duration_ms: 2, nodes: [node("select_capabilities", "Select analytical capabilities")],
      highlights: { selected: [{ id: "VM-001", name: "Remediation Effectiveness", why: "matched 'remediating'", playbook: "remediation_effectiveness" }], blocked: [] } },
    { key: "execute", title: "Execute queries and Python", description: "", status: "ok", duration_ms: 900,
      nodes: [node("execute_playbooks", "Execute playbooks", { queries: [{ purpose: "Index application names", sql: "SELECT 1", status: "ok", rows: 1, duration_ms: 1 }] })],
      highlights: { runs: [{ capability_id: "VM-001", capability_name: "Remediation Effectiveness", status: "ok", signal_count: 1, playbook: "remediation_effectiveness",
        detection_criteria: "At least 8 vulnerabilities", methodology: "Compare windows", duration_ms: 800, steps: [
          { id: "metrics", name: "Compute metrics", type: "sql", status: "ok", duration_ms: 40, python: false, queries: [{ purpose: "VM-001: Compute metrics", sql: "SELECT a.application_id FROM secdata.applications a", status: "ok", rows: 100, duration_ms: 40, tables: ["secdata.applications"] }] },
          { id: "flag", name: "Apply detection criteria", type: "python", status: "ok", duration_ms: 4, python: true, function: "filter_criteria", args: { criteria: "rate < 0.45" }, output: { flagged: 3 }, queries: [] },
        ] }], sandbox: [] } },
    { key: "signals", title: "Identify and validate signals", description: "", status: "ok", duration_ms: 3, nodes: [node("validate_signals", "Validate candidate signals")],
      highlights: { signals: [{ title: "3 applications are not remediating effectively", rank: 1, classification: "confirmed", severity: "high", priority: 88, confidence: 0.9, detection_criteria: "At least 8 vulnerabilities", capability_id: "VM-001" }] } },
    { key: "output", title: "Produce the answer", description: "", status: "ok", duration_ms: 300, nodes: [node("respond", "Return structured results")],
      highlights: { narrative: "Three applications are falling behind.", follow_ups: ["Which teams own them?"], views: [], errors: [] } },
  ],
};

describe("ExecutionTrailView", () => {
  it("shows the stages in order with domain, capabilities, signals and the answer", () => {
    render(<ExecutionTrailView trail={trail} />);
    const stages = screen.getAllByTestId("trail-stage");
    expect(stages.map((s) => within(s).getByRole("heading").textContent)).toEqual([
      "Understand the question", "Identify the domain", "Select analytical capabilities", "Execute queries and Python", "Identify and validate signals", "Produce the answer"]);
    expect(screen.getByText("Narrowest relevant domain")).toBeInTheDocument();
    expect(screen.getByText("Why: matched 'remediating'")).toBeInTheDocument();
    expect(screen.getByText("3 applications are not remediating effectively")).toBeInTheDocument();
    expect(screen.getByText("Three applications are falling behind.")).toBeInTheDocument();
  });

  it("opens a capability's steps to show the SQL and the Python that ran", () => {
    render(<ExecutionTrailView trail={trail} />);
    const steps = screen.getAllByTestId("trail-step");
    expect(steps).toHaveLength(2);
    fireEvent.click(within(steps[0]).getAllByRole("button")[0]);
    expect(screen.getByText("SELECT a.application_id FROM secdata.applications a")).toBeInTheDocument();
    fireEvent.click(within(steps[1]).getAllByRole("button")[0]);
    expect(screen.getByText(/def filter_criteria/)).toBeInTheDocument();
    expect(screen.getByText(/rate < 0.45/)).toBeInTheDocument();
  });

  it("expands everything, including node-level queries", () => {
    render(<ExecutionTrailView trail={trail} />);
    expect(screen.queryByText("SELECT 1")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
    expect(screen.getByText("SELECT 1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
    expect(screen.queryByText("SELECT 1")).not.toBeInTheDocument();
  });
});
