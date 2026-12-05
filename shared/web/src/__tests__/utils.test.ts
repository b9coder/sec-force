import { describe, expect, it } from "vitest";
import { formatCell, formatValue, msToHuman } from "@shared/lib/utils";

describe("formatValue", () => {
  it("formats percentages and changes", () => {
    expect(formatValue(0.456, "pct")).toBe("46%");
    expect(formatValue(1.5236, "pct_change")).toBe("+152%");
    expect(formatValue(-0.1, "pct_change")).toBe("-10%");
  });
  it("handles missing values", () => {
    expect(formatValue(null)).toBe("—");
    expect(formatValue(undefined, "pct")).toBe("—");
  });
  it("rounds plain numbers", () => {
    expect(formatValue(3.14159)).toBe("3.14");
    expect(formatValue(12345.6)).toBe("12,346");
  });
});

describe("formatCell / msToHuman", () => {
  it("renders timestamps and booleans", () => {
    expect(formatCell("2026-12-03T08:15:00+00:00")).toBe("2026-12-03 08:15");
    expect(formatCell(true)).toBe("true");
  });
  it("humanises durations", () => {
    expect(msToHuman(250)).toBe("250 ms");
    expect(msToHuman(2500)).toBe("2.5 s");
  });
});
