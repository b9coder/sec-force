import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { TooltipProvider } from "@shared/components/ui";
import { MetricRetrievalForm, metricContract } from "@/pages/Studio/MetricRetrievalForm";

const SPEC = {
  time_window_days: 180,
  dimensions: { team: { label: "Team" }, severity: { label: "Severity" } },
  filters: { owner: "o.name" },
  parameters: [
    { name: "severity", label: "Severity", type: "enum", values: ["critical", "high"], operators: ["eq", "in"] },
    { name: "cvss_score", label: "CVSS score", type: "number", operators: ["gte", "between"] },
  ],
  raw: { columns: [{ name: "vulnerability_id" }, { name: "cvss_score" }], page_size: 25 },
};

function setup(params: Record<string, any> = {}) {
  const onChange = vi.fn();
  render(<TooltipProvider><MetricRetrievalForm spec={SPEC} params={params} onChange={onChange} /></TooltipProvider>);
  return onChange;
}

describe("Metric retrieval form", () => {
  it("reads outputs, dimensions and parameters from the metric definition", () => {
    const c = metricContract(SPEC);
    expect(c.outputs).toEqual(["value", "breakdown", "trend", "raw"]);
    expect(c.params.map((p) => p.name)).toEqual(["severity", "cvss_score", "owner"]); // legacy filters become string parameters
    expect(metricContract({ ...SPEC, raw: undefined, time_mode: "none" }).outputs).toEqual(["value", "breakdown"]);
    expect(metricContract({ source: { type: "api", outputs: { value: {}, raw: {} } } }).outputs).toEqual(["value", "raw"]);
  });

  it("builds the request: output, paging and typed filters", () => {
    const onChange = setup({ output: "raw", filters: [{ field: "cvss_score", op: "between", value: [] }] });
    expect(screen.getByLabelText("Page size")).toHaveValue(25);
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "7, 9.5" } });
    expect(onChange).toHaveBeenLastCalledWith({ output: "raw", filters: [{ field: "cvss_score", op: "between", value: [7, 9.5] }] });
    fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "cvss_score" } });
    expect(onChange.mock.lastCall?.[0].sort).toBe("cvss_score");
  });

  it("adds a filter on the first parameter and offers enum values", () => {
    const onChange = setup({ output: "value" });
    fireEvent.click(screen.getByRole("button", { name: /add filter/i }));
    expect(onChange).toHaveBeenLastCalledWith({ output: "value", filters: [{ field: "severity", op: "eq", value: "" }] });
  });
});
