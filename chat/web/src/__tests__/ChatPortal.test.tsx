import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import App from "@/App";
import { external } from "@shared/lib/apps";

function Where() {
  const { pathname } = useLocation();
  return <div data-testid="path">{pathname}</div>;
}

function renderAt(path: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider>
          <App />
          <Where />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Analyst workspace", () => {
  beforeEach(() => {
    // every API call answers with an empty list; these tests are about layout and routing
    vi.stubGlobal("fetch", vi.fn(async () => new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } })));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("keeps the analyst workspace to analysis, with a link to the admin portal", async () => {
    renderAt("/jobs");
    const nav = await screen.findByRole("navigation");
    expect(within(nav).getByRole("link", { name: "Chat" })).toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "Ontology" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Admin portal/ })).toHaveAttribute("href", "http://localhost:8081/admin");
  });

  it("puts analysis plans in the analyst workspace", async () => {
    renderAt("/plans");
    const nav = await screen.findByRole("navigation");
    expect(within(nav).getByRole("link", { name: "Analysis Plans" })).toHaveAttribute("href", "/plans");
    expect(await screen.findByText("No plans yet")).toBeInTheDocument();
  });

  it("sends old admin addresses to the admin portal, keeping the id", async () => {
    const go = vi.spyOn(external, "go").mockImplementation(() => {});
    renderAt("/catalog/VM-001");
    await vi.waitFor(() => expect(go).toHaveBeenCalledWith("http://localhost:8081/admin/catalog/VM-001"));
    renderAt("/admin/studio/metric?x=1");
    await vi.waitFor(() => expect(go).toHaveBeenCalledWith("http://localhost:8081/admin/studio/metric?x=1"));
  });
});
