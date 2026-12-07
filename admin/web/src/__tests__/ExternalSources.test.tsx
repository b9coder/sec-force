import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import ExternalSourcesPage, { type ExternalSource } from "@/pages/ExternalSources/ExternalSourcesPage";

const run = {
  id: 7, source_key: "cisa_kev", trigger: "scheduled", mode: "full", status: "succeeded", triggered_by: "scheduler",
  started_at: "2026-12-06T21:00:00+00:00", finished_at: "2026-12-06T21:00:03+00:00", duration_ms: 3100, retrieved: 1484, inserted: 2, updated: 1,
  unchanged: 1481, removed: 0, attempts: 1, source_version: "2026.12.04", published_at: "2026-12-04T15:00:00+00:00", error: null, logs: [],
};

function source(over: Partial<ExternalSource> = {}): ExternalSource {
  return {
    key: "cisa_kev", name: "CISA Known Exploited Vulnerabilities (KEV)", description: "CISA's catalog", provider: "CISA",
    url: "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json", homepage: "https://www.cisa.gov/known-exploited-vulnerabilities-catalog",
    data_elements: ["CVE identifier", "Date added"], enabled: true, interval_hours: 24, run_at: "21:00", stale_after_hours: 72, full_sync_every_days: 1,
    status: "active", running: false, stale: false, last_success_at: "2026-12-06T21:00:03+00:00", last_attempt_at: "2026-12-06T21:00:00+00:00",
    last_full_sync_at: "2026-12-06T21:00:03+00:00", next_run_at: "2026-12-07T21:00:00+00:00",
    last_counts: { retrieved: 1484, inserted: 2, updated: 1, unchanged: 1481 }, last_error: null, source_version: "2026.12.04",
    published_at: "2026-12-04T15:00:00+00:00", records: 1484, updated_by: "system", last_run: run as any, ...over,
  };
}

const epss = () => source({ key: "first_epss", name: "FIRST EPSS", status: "failed", last_error: "HTTP 503 from https://api.first.org/data/v1/epss after 4 attempts",
  stale: true, run_at: "14:30", interval_hours: 24, stale_after_hours: 48, full_sync_every_days: 7, last_run: { ...run, id: 8, source_key: "first_epss", status: "failed", attempts: 4 } as any });

let calls: { url: string; method: string; body?: any }[] = [];
let sources: ExternalSource[] = [];

function respond(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
}

function renderPage() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <TooltipProvider>
          <ExternalSourcesPage />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("External Data Sources", () => {
  beforeEach(() => {
    calls = [];
    sources = [source(), epss()];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (url.endsWith("/refresh")) {
        sources = sources.map((s) => (url.includes(s.key) ? { ...s, running: true, status: "syncing",
          last_run: { ...run, status: "running", trigger: "manual", logs: [{ at: "2026-12-07T09:00:00+00:00", message: "Downloading the KEV catalog" }] } as any } : s));
        return respond({ run_id: 9, status: "running" }, 202);
      }
      if (method === "PATCH") return respond({ ...sources[0], ...JSON.parse(String(init!.body)) });
      if (url.includes("/audit")) return respond([{ id: 1, at: "2026-12-07T08:00:00+00:00", actor: "local-admin", role: "admin", action: "update_config", key: "first_epss",
        details: { changes: { interval_hours: { from: 24, to: 12 } } } }]);
      if (url.includes("/runs")) return respond([run]);
      return respond(sources);
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows each source with its status, schedule, sync times, counts and most recent error", async () => {
    renderPage();
    const kev = await screen.findByTestId("source-cisa_kev");
    expect(within(kev).getByTestId("source-status")).toHaveTextContent("Active");
    expect(kev).toHaveTextContent("Every 24 h from 21:00 UTC");
    expect(kev).toHaveTextContent("Last successful sync");
    expect(kev).toHaveTextContent("Next scheduled sync");
    expect(within(kev).getByTestId("source-counts")).toHaveTextContent("1484 retrieved · 2 inserted · 1 updated · 1481 unchanged");
    expect(kev).toHaveTextContent("CVE identifier");

    const e = screen.getByTestId("source-first_epss");
    expect(within(e).getByTestId("source-status")).toHaveTextContent("Failed");
    expect(within(e).getByTestId("source-status")).toHaveTextContent("Stale");
    expect(within(e).getByTestId("error-first_epss")).toHaveTextContent("HTTP 503");
    expect(within(e).getByTestId("error-first_epss")).toHaveTextContent("last successfully ingested data is unchanged");

    const audit = await screen.findByTestId("source-audit");
    expect(audit).toHaveTextContent("Configuration changed");
    expect(audit).toHaveTextContent("interval hours: 24 → 12");
    expect(audit).toHaveTextContent("FIRST EPSS");
  });

  it("starts a refresh, then shows Syncing with progress and disables a second refresh", async () => {
    renderPage();
    const btn = await screen.findByTestId("refresh-cisa_kev");
    fireEvent.click(btn);
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/api/admin/external-sources/cisa_kev/refresh"))).toBe(true));
    const kev = screen.getByTestId("source-cisa_kev");
    await waitFor(() => expect(within(kev).getByTestId("source-status")).toHaveTextContent("Syncing"));
    expect(within(kev).getByTestId("progress-cisa_kev")).toHaveTextContent("Downloading the KEV catalog");
    expect(screen.getByTestId("refresh-cisa_kev")).toBeDisabled();
  });

  it("saves the schedule and toggles a source", async () => {
    renderPage();
    const sched = await screen.findByTestId("schedule-first_epss");
    fireEvent.change(within(sched).getByLabelText("Sync every (hours)"), { target: { value: "12" } });
    fireEvent.click(within(sched).getByRole("button", { name: /Save schedule/ }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ interval_hours: 12, run_at: "14:30", stale_after_hours: 48, full_sync_every_days: 7 }));
    fireEvent.click(screen.getByRole("switch", { name: "Enable CISA Known Exploited Vulnerabilities (KEV)" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.url.endsWith("/cisa_kev") && c.body?.enabled === false)).toBe(true));
  });
});
