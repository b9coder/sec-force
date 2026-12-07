import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import { AssistantMessage } from "@/pages/Chat/parts";
import type { ChatMessage, Insight } from "@shared/types";

const sig = (id: string, title: string, extra: Record<string, unknown> = {}) =>
  ({
    id, capability_id: id, capability_name: "x", domain: "vulnerability", title, summary: "s", severity: "high", affected_entities: [], metrics: [], trend: null,
    evidence: { columns: [], rows: [], row_count: 1, calculations: [] }, recommended_action: "r", methodology: "m", scores: {}, priority: 60, confidence: 0.9,
    confidence_label: "high", classification: "confirmed", hypotheses: [], relationships: [], sql: [], data_sources: [], how_discovered: "x", ...extra,
  }) as unknown as Insight;

describe("Chat answers across analytical perspectives", () => {
  it("answers first, then groups material outcomes from other perspectives", () => {
    const msg: ChatMessage = {
      id: "m1", role: "assistant", content: "Answer.", created_at: "",
      meta: { insights: [sig("VM-003", "3 teams miss SLAs", { analytics_type: "descriptive" }), sig("VM-022", "5 applications are likely to miss SLAs", { analytics_type: "predictive", complementary: true })] },
    };
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <TooltipProvider>
            <AssistantMessage message={msg} busy={false} isLast onFollowUp={() => {}} onApprove={() => {}} />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const also = screen.getByTestId("complementary-outcomes");
    expect(also).toHaveTextContent("Also worth knowing: other analytical perspectives");
    expect(within(also).getByText("5 applications are likely to miss SLAs")).toBeInTheDocument();
    expect(within(also).queryByText("3 teams miss SLAs")).not.toBeInTheDocument();
    expect(screen.getByText("3 teams miss SLAs")).toBeInTheDocument();
  });
});
