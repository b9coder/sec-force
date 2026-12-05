import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { TooltipProvider } from "@shared/components/ui";
import { RecordsView } from "@shared/components/analysis/RecordsView";
import { AssistantMessage, splitAnalysis } from "@/pages/Chat/parts";
import { toCsv } from "@shared/lib/csv";

const rows = Array.from({ length: 12 }, (_, i) => ({
  vulnerability_id: `VULN${i}`, cve_id: `CVE-2025-${1000 + i}`, title: i === 3 ? "Weak, \"quoted\" cipher" : `Issue ${i}`, severity: i < 4 ? "critical" : "high",
  status: "open", server_id: "SRV0077", server_hostname: "pro-db-0077", application_id: "APP1", application_name: "Advisor API",
}));
const VIEW = {
  type: "data_table", kind: "records", title: "Vulnerabilities for server pro-db-0077", entity: "vulnerability", entity_name: "Vulnerability",
  anchor: { entity: "server", ids: ["SRV0077"], names: ["pro-db-0077"] }, filters: { status: ["open"] },
  segments: [{ entity: "application", label: "internet-facing applications", matched: 30, where: [{ column: "internet_facing", op: "bool", value: true }] }], columns: Object.keys(rows[0]), rows,
  row_count: 46, returned: 46, truncated: false, row_cap: 5000, sql: "SELECT t.* FROM secdata.vulnerabilities t", data_sources: ["secdata.vulnerabilities"],
  profile: { highlights: [], breakdowns: [{ column: "severity", items: [{ value: "critical", count: 4 }, { value: "high", count: 8 }] }] },
  explanation: "Retrieved vulnerabilities directly.", params: { anchor_ids: ["SRV0077"] }, export: { sql: "x", params: {}, entity: "vulnerability" },
};

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn(async () => new Response("vulnerability_id\nVULN0\n", { status: 200, headers: { "Content-Type": "text/csv", "Content-Disposition": 'attachment; filename="vulns.csv"', "X-Row-Count": "46", "X-Truncated": "false", "X-Row-Cap": "5000" } }));
  vi.stubGlobal("fetch", fetchMock);
  (URL as any).createObjectURL = vi.fn(() => "blob:x");
  (URL as any).revokeObjectURL = vi.fn();
});
afterEach(() => vi.unstubAllGlobals());

const wrap = (ui: React.ReactNode) => render(<MemoryRouter><TooltipProvider>{ui}</TooltipProvider></MemoryRouter>);

describe("Records view", () => {
  it("shows the requested records with their scope and downloads the full result from the server", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    wrap(<RecordsView view={VIEW} index={0} investigationId="inv_1" />);
    expect(screen.getByText("Vulnerabilities for server pro-db-0077")).toBeInTheDocument();
    expect(screen.getByText("46 records")).toBeInTheDocument();
    expect(screen.getByText(/server: pro-db-0077/)).toBeInTheDocument();
    expect(screen.getByText(/on internet-facing applications \(30\)/)).toBeInTheDocument();
    expect(screen.getByText("VULN0")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter rows"), { target: { value: "CVE-2025-1003" } });
    expect(screen.queryByText("VULN0")).not.toBeInTheDocument();
    expect(screen.getByText("VULN3")).toBeInTheDocument();

    fireEvent.click(screen.getByText("How these records were retrieved"));
    expect(await screen.findByTestId("sql-params")).toHaveTextContent(":anchor_ids = [SRV0077]");
    fireEvent.click(screen.getByRole("button", { name: "Download CSV" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/investigations/inv_1/views/0/export.csv", expect.anything()));
    expect(await screen.findByText("Downloaded 46 rows.")).toBeInTheDocument();
    expect(click).toHaveBeenCalled();
  });

  it("puts the records between the summary and the additional analysis in the answer", () => {
    const content = "**Found 46 vulnerabilities** — in the table below.\n\n**Additional analysis**\n\nApps on this server are not remediating.";
    expect(splitAnalysis(content)[1]).toMatch(/^\*\*Additional analysis/);
    wrap(<AssistantMessage message={{ id: "m", role: "assistant", content, investigation_id: "inv_1", created_at: "", meta: { status: "completed", analysis: { category: "retrieval", views: [VIEW] } as any } } as any} busy={false} isLast onFollowUp={() => {}} onApprove={() => {}} />);
    const order = ["Found 46 vulnerabilities", "Vulnerabilities for server pro-db-0077", "Apps on this server are not remediating."].map((t) => screen.getByText(t, { exact: false }));
    expect(order[0].compareDocumentPosition(order[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(order[1].compareDocumentPosition(order[2]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("writes valid CSV", () => {
    expect(toCsv(["a", "b"], [{ a: 'x,"y"', b: null }, { a: 1, b: "line\nbreak" }])).toBe('a,b\r\n"x,""y""",\r\n1,"line\nbreak"\r\n');
  });
});

describe("Working set in the chat", () => {
  it("shows what follow-ups apply to and sends fresh=true once cleared", async () => {
    const { default: App } = await import("@/App");
    const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
    const sent: any[] = [];
    (Element.prototype as any).scrollIntoView = vi.fn();
    const conv = {
      id: "c1", title: "t", created_at: "", messages: [
        { id: "u1", role: "user", content: "List critical open vulnerabilities on Onboarding Portal", created_at: "", meta: {} },
        { id: "a1", role: "assistant", content: "**Found 2 vulnerabilities**", investigation_id: "inv_1", created_at: "",
          meta: { status: "completed", focus: { entity_type: "records", label: "the 2 vulnerabilities from the previous answer", title: "Vulnerabilities for application Onboarding Portal" } } },
      ],
    };
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/messages")) {
        sent.push(JSON.parse(String(init?.body)));
        return new Response("event: done\ndata: {}\n\n", { status: 200, headers: { "Content-Type": "text/event-stream" } });
      }
      if (String(url).startsWith("/api/chat/conversations/c1")) return new Response(JSON.stringify(conv), { status: 200, headers: { "Content-Type": "application/json" } });
      return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={["/chat/c1"]}><TooltipProvider><App /></TooltipProvider></MemoryRouter></QueryClientProvider>);
    const chip = await screen.findByTestId("working-set");
    expect(chip).toHaveTextContent("Follow-ups apply to the 2 vulnerabilities from the previous answer");
    const box = screen.getByPlaceholderText(/Ask a security question/);
    fireEvent.change(box, { target: { value: "Analyze these" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(sent[0]).toMatchObject({ content: "Analyze these", fresh: false }));
    fireEvent.click(screen.getByRole("button", { name: "Clear working set" }));
    expect(chip).toHaveTextContent("Next question starts fresh");
    fireEvent.change(box, { target: { value: "Is incident volume increasing?" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(sent[1]).toMatchObject({ fresh: true }));
  });
});
