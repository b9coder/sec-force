import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { TooltipProvider } from "@/components/ui";
import { AssistantMessage } from "@/pages/Chat/parts";

const wrap = (ui: React.ReactNode) => render(<MemoryRouter><TooltipProvider>{ui}</TooltipProvider></MemoryRouter>);

const SINGLE = {
  mode: "single", primary: "vulnerability", domains: ["vulnerability"], requested_by: "default",
  reason: "Narrowest relevant domain: Vulnerability Management. Other domains are not used unless you ask for them.",
  names: { vulnerability: "Vulnerability Management", soc: "Security Operations (SOC)" },
};
const SUGG = [{ domain: "soc", domain_name: "Security Operations (SOC)", question: "Expand this analysis to Security Operations (SOC)",
  why: "The teams in this answer connect to assets in Security Operations (SOC) (3 relationship hops)." }];
const PLAN = {
  plan_id: "pln_1", status: "completed", category: "descriptive", domain_scope: SINGLE,
  scope_text: "Single domain: Vulnerability Management. Narrowest relevant domain.", data_sources: ["secdata.vulnerabilities", "secdata.teams"],
  uses_python: true, python_note: "Python (pandas) runs inside the governed playbook engine.",
  steps: [
    { id: "s1", kind: "capability", title: "VM-003 SLA Compliance", status: "completed", python: true,
      steps: [{ name: "Compute entity metrics", type: "sql", python: false }, { name: "Peer population statistics", type: "stats", python: true }] },
    { id: "s2", kind: "validate", title: "Validate signals", status: "completed", python: false, steps: [] },
  ],
};

function message(meta: any) {
  return { id: "m", role: "assistant", content: "3 teams are missing SLAs.", investigation_id: "inv_1", created_at: "", meta: { status: "completed", ...meta } } as any;
}

describe("Domain-first answers", () => {
  it("shows the domain scope and offers other domains as an explicit choice, not as a follow-up chip", () => {
    const ask = vi.fn();
    wrap(<AssistantMessage message={message({ domain_scope: SINGLE, cross_domain_suggestions: SUGG, plan_view: PLAN,
      follow_ups: ["Expand this analysis to Security Operations (SOC)", "Which teams are getting worse?"] })} busy={false} isLast onFollowUp={ask} onApprove={() => {}} />);
    const banner = screen.getByTestId("domain-scope");
    expect(banner).toHaveTextContent("Vulnerability Management");
    expect(banner).toHaveTextContent("narrowest relevant domain");
    expect(banner).toHaveTextContent("Related domains (not analysed)");
    // the expansion appears once (in the banner), the other follow-up stays a chip
    expect(screen.getAllByText(/Expand to Security Operations \(SOC\)/)).toHaveLength(1);
    expect(screen.getByText("Which teams are getting worse?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Expand to Security Operations/ }));
    expect(ask).toHaveBeenCalledWith("Expand this analysis to Security Operations (SOC)");
  });

  it("makes the analytical plan visible: scope, data sources, steps and where Python ran", () => {
    wrap(<AssistantMessage message={message({ domain_scope: SINGLE, plan_view: PLAN })} busy={false} isLast onFollowUp={() => {}} onApprove={() => {}} />);
    const plan = screen.getByTestId("analytical-plan");
    expect(plan).toHaveTextContent("Analytical plan");
    expect(plan).toHaveTextContent("Python");
    fireEvent.click(screen.getByText("Analytical plan"));
    expect(screen.getByText("Single domain: Vulnerability Management. Narrowest relevant domain.")).toBeInTheDocument();
    expect(screen.getByText("secdata.teams")).toBeInTheDocument();
    expect(screen.getByText("VM-003 SLA Compliance")).toBeInTheDocument();
    expect(screen.getByText("Peer population statistics")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open the plan/ })).toHaveAttribute("href", "/plans/pln_1");
  });

  it("labels a cross-domain answer with who asked for it and offers no expansion", () => {
    const cross = { ...SINGLE, mode: "cross", domains: ["vulnerability", "soc"], requested_by: "user_approval", reason: "You asked to expand the analysis." };
    wrap(<AssistantMessage message={message({ domain_scope: cross, cross_domain_suggestions: [] })} busy={false} isLast onFollowUp={() => {}} onApprove={() => {}} />);
    const banner = screen.getByTestId("domain-scope");
    expect(banner).toHaveTextContent("Cross-domain analysis");
    expect(banner).toHaveTextContent("Security Operations (SOC)");
    expect(banner).toHaveTextContent("expanded with your approval");
    expect(screen.queryByText("Related domains (not analysed)", { exact: false })).not.toBeInTheDocument();
  });
});
