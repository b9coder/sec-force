import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import { BranchBar, DrilldownPanel } from "@shared/components/investigation/SignalDrilldown";
import { AssistantMessage } from "@/pages/Chat/parts";
import type { ChatMessage, Drilldown, Insight } from "@shared/types";

const wrap = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <TooltipProvider>{ui}</TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

const rows = (page: number) => Array.from({ length: 25 }, (_, i) => ({ vulnerability_id: `V${page}-${i}`, application: "Trade Gateway" }));
let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn(async (url: string) => {
    const page = Number(new URL(url, "http://x").searchParams.get("page") ?? 1);
    return new Response(JSON.stringify({ source: "metric open_vulnerabilities (raw records)", columns: ["vulnerability_id", "application"], rows: rows(page), pagination: { page, page_size: 25, total: 60 } }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const DRILL: Drilldown = {
  signal: {
    id: "ins_apps", title: "18 applications are not remediating vulnerabilities effectively", severity: "high", entity_key: "application", entity_label: "application",
    entity_count: 2, entities: [{ id: "APP1", name: "Trade Gateway" }, { id: "APP2", name: "Billing Console" }], parent: null,
  },
  branch: { id: "br_1", turns: 2 },
  mode: "relation",
  others: [{ id: "ins_srv", title: "9 servers are slow to remediate", entity_label: "server" }],
  revalidation: { status: "changed", detail: "2 values moved since detection." },
  plan: [
    { id: "s1", kind: "relation", title: "Open vulnerabilities on the flagged servers", status: "completed" },
    { id: "s2", kind: "python", title: "Peer deviation in the sandbox", status: "completed" },
    { id: "s3", kind: "gap", title: "No monthly history", status: "skipped" },
  ],
  tables: [{ title: "Related servers", kind: "related", columns: ["name", "count"], rows: [{ name: "pro-db-0077", count: 12 }], total: 1 }],
  records: { source: "metric open_vulnerabilities (raw records)", columns: ["vulnerability_id", "application"], rows: rows(1).slice(0, 10), pagination: { page: 1, page_size: 10, total: 60 } },
  links: [{ from: "ins_apps", to: "ins_srv", kind: "associated_with", strong: true, basis: { statement: "41% of the open count is on the flagged servers.", causal: false } }],
  time_window: { start: "2026-06-01", end: "2026-11-30" },
  package_id: "evp_1",
};

describe("Signal investigation", () => {
  it("shows the signal, branch, evidence check, plan, links and the records behind it, paged", async () => {
    wrap(<DrilldownPanel drilldown={DRILL} />);
    expect(screen.getByText(DRILL.signal!.title)).toBeInTheDocument();
    expect(screen.getByText("Branch · turn 2")).toBeInTheDocument();
    expect(screen.getByText(/Evidence changed since detection/)).toBeInTheDocument();
    expect(screen.getByText("2 applications")).toBeInTheDocument();
    expect(screen.getByText(/Window 2026-06-01/)).toBeInTheDocument();
    expect(screen.getByText(/With: “9 servers are slow to remediate”/)).toBeInTheDocument();
    // the plan is visible on demand, with the sandbox step
    fireEvent.click(screen.getByRole("button", { name: /Investigation plan/ }));
    expect(screen.getByText("Peer deviation in the sandbox")).toBeInTheDocument();
    expect(screen.getByText(/2 of 3 steps completed/)).toBeInTheDocument();
    // association, never causation
    expect(screen.getByText("Associated with")).toBeInTheDocument();
    expect(screen.getByText(/not evidence that one signal causes another/)).toBeInTheDocument();
    // the records inspector reads every page through the governed endpoint
    fireEvent.click(screen.getByRole("button", { name: /Inspect all records/ }));
    await waitFor(() => expect(screen.getByText("V1-0")).toBeInTheDocument());
    expect(fetchMock.mock.calls[0][0]).toContain("/api/signals/ins_apps/records?page=1&page_size=25");
    expect(screen.getByText(/Page 1 of 3/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(screen.getByText("V2-0")).toBeInTheDocument());
  });

  it("offers the candidate signals when a reference is ambiguous", () => {
    const pick = vi.fn();
    wrap(<DrilldownPanel drilldown={{ clarify: { text: "Which signal?", options: [{ id: "a", title: "Team bottlenecks" }, { id: "b", title: "Team effectiveness" }] } }} onInvestigate={pick} />);
    fireEvent.click(screen.getByText("Team effectiveness"));
    expect(pick).toHaveBeenCalledWith("b", "Team effectiveness");
  });

  it("puts an Investigate action, the entity preview and the evidence summary on each signal", () => {
    const sig: Insight = {
      id: "ins_apps", capability_id: "VM-001", capability_name: "Remediation Effectiveness", domain: "vulnerability", title: "18 applications are not remediating",
      summary: "x", severity: "high", affected_count: 18, entity_type: "application",
      affected_entities: ["Trade Gateway", "Billing Console", "Payments Processor", "Advisor API", "Ledger"].map((n, i) => ({ type: "application", id: `A${i}`, name: n, metrics: {} })),
      metrics: [], trend: null, evidence: { columns: [], rows: [], row_count: 18, calculations: [] }, methodology: "m", scores: {}, priority: 60, confidence: 0.9,
      confidence_label: "high", classification: "confirmed", hypotheses: [], relationships: [], sql: [{ purpose: "p", sql: "select 1" }] as any, data_sources: ["secdata.vulnerabilities"],
      how_discovered: "x", time_period: { start: "2026-06-01", end: "2026-11-30", lookback_days: 180 },
    } as unknown as Insight;
    const msg: ChatMessage = { id: "m1", role: "assistant", content: "Found 1 signal.", created_at: "", meta: { insights: [sig] } };
    const onInvestigate = vi.fn();
    wrap(<AssistantMessage message={msg} busy={false} isLast onFollowUp={() => {}} onApprove={() => {}} onInvestigate={onInvestigate} />);
    expect(screen.getByTestId("entity-preview")).toHaveTextContent("18 applications");
    expect(screen.getByTestId("entity-preview")).toHaveTextContent("+14 more");
    expect(screen.getByTestId("evidence-summary")).toHaveTextContent("Detected by VM-001 · 2026-06-01 → 2026-11-30 · 18 evidence rows · 1 governed query");
    fireEvent.click(screen.getByRole("button", { name: /Investigate/ }));
    expect(onInvestigate).toHaveBeenCalledWith("ins_apps", "18 applications are not remediating");
  });

  it("lists the investigation branches and selects one for the next question", () => {
    const sel = vi.fn();
    wrap(
      <BranchBar
        branches={[
          { id: "br1", signal_id: "s1", title: "Applications", entity_key: "application", entity_count: 6, turns: 3, status: "open", child_signals: 2, runs: [] },
          { id: "br2", signal_id: "s2", title: "Components", entity_key: "vulnerability.component", entity_count: 3, turns: 1, status: "open", child_signals: 0, runs: [] },
        ]}
        activeId={null}
        onSelect={sel}
      />,
    );
    fireEvent.click(screen.getByText("Components"));
    expect(sel).toHaveBeenCalledWith("s2");
  });
});
