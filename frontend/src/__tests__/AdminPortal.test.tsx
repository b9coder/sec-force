import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@/components/ui";
import App from "@/App";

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

describe("Admin portal", () => {
  beforeEach(() => {
    // every API call answers with an empty list; these tests are about layout and routing
    vi.stubGlobal("fetch", vi.fn(async () => new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } })));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows the admin shell and an overview card for each area", async () => {
    renderAt("/admin");
    expect(await screen.findByText("Administration")).toBeInTheDocument();
    expect(screen.getByText("SecForce Admin")).toBeInTheDocument();
    const nav = screen.getByRole("navigation");
    for (const label of ["Overview", "Ontology", "Analytical Catalog", "Playbooks", "Data Explorer", "Settings"]) {
      expect(within(nav).getByRole("link", { name: label })).toBeInTheDocument();
    }
    expect(screen.getByRole("link", { name: /Back to analyst workspace/ })).toHaveAttribute("href", "/chat");
  });

  it("keeps the analyst workspace to analysis, with a link to the admin portal", async () => {
    renderAt("/jobs");
    const nav = await screen.findByRole("navigation");
    expect(within(nav).getByRole("link", { name: "Chat" })).toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "Ontology" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Admin portal/ })).toHaveAttribute("href", "/admin");
  });

  it("redirects old addresses into the admin portal, keeping the id", async () => {
    renderAt("/catalog/VM-001");
    expect(await screen.findByText("SecForce Admin")).toBeInTheDocument();
    expect(screen.getByTestId("path")).toHaveTextContent("/admin/catalog/VM-001");
  });
});
