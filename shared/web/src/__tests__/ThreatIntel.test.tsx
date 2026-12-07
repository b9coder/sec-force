import { describe, expect, it } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@shared/components/ui";
import { InsightCard } from "@shared/components/insights/InsightCard";
import type { Insight, ThreatIntel } from "@shared/types";

const wrap = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <TooltipProvider>{ui}</TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

const base = {
  capability_id: "VM-002", capability_name: "x", domain: "vulnerability", severity: "high", affected_entities: [], metrics: [], trend: null,
  evidence: { columns: ["a"], rows: [{ a: 1 }], row_count: 1, calculations: [] }, methodology: "m", scores: {}, priority: 92, confidence: 0.9,
  confidence_label: "high", classification: "confirmed", hypotheses: [], relationships: [], sql: [], data_sources: ["secdata.vulnerabilities"],
  how_discovered: "x", title: "Critical findings are aging", summary: "s", recommended_action: "Review",
};

const KEV_URL = "https://www.cisa.gov/known-exploited-vulnerabilities-catalog?search_api_fulltext=CVE-2022-22965";

function intel(over: Partial<ThreatIntel> = {}): ThreatIntel {
  return {
    scope: "open vulnerabilities of the 3 applications in this signal",
    sources: [
      { source: "cisa_kev", name: "CISA KEV", url: "https://www.cisa.gov/known-exploited-vulnerabilities-catalog", catalog_version: "2026.12.04",
        released_at: "2026-12-04T15:00:00+00:00", fetched_at: "2026-12-06T21:00:00+00:00", mode: "live" },
      { source: "first_epss", name: "FIRST EPSS", url: "https://www.first.org/epss/", released_at: "2026-12-06", fetched_at: "2026-12-06T14:30:00+00:00", mode: "live" },
    ],
    summary: {
      open_vulnerabilities: 20, cves: 9, enriched_vulnerabilities: 9, enriched_cves: 2,
      kev: { vulnerabilities: 7, cves: ["CVE-2022-22965"], ransomware_cves: [], internet_facing: 3, critical_applications: 2, overdue: 4 },
      epss_high: { vulnerabilities: 2, cves: ["CVE-2022-42889"] }, epss_elevated: { vulnerabilities: 0, cves: [] }, epss_rising_cves: [],
      not_enriched: { product_mismatch: 2 }, no_intel_vulnerabilities: 9,
    },
    priority: { before: 77, after: 92, uplift: 15, points: 15, capped: false, rule: "rule",
      reasons: [{ factor: "kev", points: 12, findings: 7, reason: "7 open findings are on CISA KEV" }] },
    statement: "Priority raised: 7 of its open findings are on CISA KEV.",
    recommended_action: "Remediate the 7 KEV-listed findings first.",
    interpretation: { kev: "KEV confirms exploitation in the wild; it is not proof of widespread exploitation.",
      epss: "EPSS estimates the probability of exploitation activity in the next 30 days; it is not a prediction that a particular application will be compromised." },
    cves: [
      { cve_id: "CVE-2022-22965", component: "web-framework", product: "Spring Framework", installed_version: "5.3.17", mapping_status: "mapped", enriched: true,
        nvd_url: "https://nvd.nist.gov/vuln/detail/CVE-2022-22965", open_vulnerabilities: 7, applications: ["Payments"], servers: ["web-01"],
        application_count: 3, server_count: 1, overdue: 4, max_age_days: 120, internet_facing: 3, critical_applications: 2,
        mapping_reason: "Spring Framework 5.3.17 is within the affected versions.",
        kev: { listed: true, date_added: "2022-04-04", ransomware: false, name: "Spring4Shell", url: KEV_URL },
        epss: { epss: 0.002, percentile: 0.4, date: "2026-12-06", tier: "low", url: "https://www.first.org/epss/" } },
      { cve_id: "CVE-2022-42889", component: "template-engine", mapping_status: "mapped", enriched: true, nvd_url: "https://nvd.nist.gov/vuln/detail/CVE-2022-42889",
        open_vulnerabilities: 2, applications: [], servers: [], application_count: 1, server_count: 0, overdue: 0, max_age_days: 30, internet_facing: 0,
        critical_applications: 0, epss: { epss: 0.94, percentile: 0.999, date: "2026-12-06", tier: "high", url: "https://www.first.org/epss/" } },
    ],
    entities: [],
    vulnerabilities: [
      { vulnerability_id: "V1", cve_id: "CVE-2022-22965", component: "web-framework", application: "Payments", hostname: "web-01", age_days: 120,
        is_overdue: true, mapping_status: "mapped", kev_listed: true, kev_ransomware: false, epss: 0.002 },
    ],
    ...over,
  } as ThreatIntel;
}

describe("Threat intelligence on signal cards", () => {
  it("keeps confirmed exploitation (KEV) apart from estimated likelihood (EPSS) and explains the priority change", () => {
    wrap(<InsightCard insight={{ ...base, threat_intel: intel() } as unknown as Insight} />);
    const ti = screen.getByTestId("threat-intel");
    expect(within(ti).getByTestId("ti-priority")).toHaveTextContent("Priority 77 → 92 (+15)");
    const kev = within(ti).getByTestId("ti-kev");
    expect(kev).toHaveTextContent("Confirmed exploitation in the wild (CISA KEV)");
    expect(within(kev).getByText("CVE-2022-22965")).toHaveAttribute("href", KEV_URL);
    const epss = within(ti).getByTestId("ti-epss");
    expect(epss).toHaveTextContent("Estimated likelihood");
    expect(epss).toHaveTextContent("EPSS 94.0%");
    expect(epss).toHaveTextContent("not a prediction that a particular application will be compromised");
    expect(epss).toHaveTextContent(/CVE-2022-22965: EPSS is low, but it stays prioritised/);
    expect(within(ti).getByTestId("ti-reasons")).toHaveTextContent("+12");
    expect(ti).toHaveTextContent("Threat-informed next action: Remediate the 7 KEV-listed findings first.");
    expect(within(ti).getByTestId("ti-not-enriched")).toHaveTextContent("2 findings where the CVE is for another product");
    expect(within(ti).getByTestId("ti-sources")).toHaveTextContent("catalog 2026.12.04");
    expect(within(ti).queryByTestId("ti-limitations")).toBeNull();
  });

  it("drills down from the signal to CVEs, applications and servers", () => {
    wrap(<InsightCard insight={{ ...base, threat_intel: intel() } as unknown as Insight} />);
    fireEvent.click(screen.getByText(/Evidence per vulnerability/));
    expect(screen.getByTestId("ti-drilldown")).toBeInTheDocument();
  });

  it("discloses stale or unavailable sources instead of treating missing intelligence as negative evidence", () => {
    const limitations = ["CISA KEV data is stale (last refreshed 30 days ago, beyond the 72-hour freshness threshold): a finding not shown as KEV-listed may still be on the current catalog."];
    const ti = intel({
      limitations,
      freshness: { cisa_kev: { source: "cisa_kev", label: "CISA KEV", state: "stale", fetched_at: "2026-11-07T00:00:00+00:00", age_hours: 720, stale_after_hours: 72 } },
      cves: intel().cves.filter((c) => !c.kev),
    });
    wrap(<InsightCard insight={{ ...base, threat_intel: ti } as unknown as Insight} />);
    const note = screen.getByTestId("ti-limitations");
    expect(note).toHaveTextContent("Threat intelligence is incomplete.");
    expect(note).toHaveTextContent("CISA KEV data is stale");
    expect(note).toHaveTextContent("not treated as evidence that a finding is not exploited");
    expect(screen.getByTestId("ti-kev")).toHaveTextContent("stored KEV data, which is not current");
  });
});
