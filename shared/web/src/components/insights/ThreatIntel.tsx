import React from "react";
import { AlertTriangle, ArrowDownRight, ArrowRight, ArrowUpRight, ChevronDown, ExternalLink, Gauge, ShieldAlert, Skull, Target } from "lucide-react";
import type { Insight, ThreatIntel, ThreatIntelCve, ThreatIntelVulnerability } from "@shared/types";
import { Badge, Tip } from "@shared/components/ui";
import { cn } from "@shared/lib/utils";

const pct = (v?: number | null, digits = 1) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(digits)}%`);
const when = (v?: string | null) => (v ? v.replace("T", " ").replace(/\+00:00$|Z$/, " UTC").slice(0, 20) : "—");

const MAPPING_TEXT: Record<string, string> = {
  product_mismatch: "CVE is for another product",
  version_not_affected: "installed version not affected",
  version_unverified: "affected versions not verifiable",
  unmapped_component: "component not in the software inventory",
};

function Trend({ direction }: { direction?: string | null }) {
  if (direction === "rising") return <Tip content="EPSS rising over the last 30 days"><ArrowUpRight className="inline size-3.5 text-red-600" aria-label="rising" /></Tip>;
  if (direction === "falling") return <Tip content="EPSS falling over the last 30 days"><ArrowDownRight className="inline size-3.5 text-emerald-600" aria-label="falling" /></Tip>;
  if (direction === "stable") return <Tip content="EPSS stable over the last 30 days"><ArrowRight className="inline size-3.5 text-slate-400" aria-label="stable" /></Tip>;
  return null;
}

function SourceLine({ ti }: { ti: ThreatIntel }) {
  return (
    <div data-testid="ti-sources" className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-500">
      {ti.sources.map((s) => (
        <span key={s.source}>
          <a href={s.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 font-medium text-blue-700 hover:underline">
            {s.source === "cisa_kev" ? "CISA KEV" : s.source === "first_epss" ? "FIRST EPSS" : "NVD"} <ExternalLink className="size-3" />
          </a>{" "}
          {s.source === "cisa_kev" && s.catalog_version ? `catalog ${s.catalog_version}, released ${when(s.released_at)}; ` : ""}
          {s.source === "first_epss" && s.released_at ? `scores of ${s.released_at}${s.catalog_version ? ` (${s.catalog_version})` : ""}; ` : ""}
          fetched {when(s.fetched_at)}
          {s.mode === "snapshot" && (
            <Tip content={s.note ?? "Read from the committed snapshot, not the live feed"}>
              <Badge variant="outline" className="ml-1 py-0 text-[10px]">snapshot</Badge>
            </Tip>
          )}
        </span>
      ))}
    </div>
  );
}

type Grouping = "cve" | "application" | "component" | "server";
const GROUPS: { key: Grouping; label: string; of: (v: ThreatIntelVulnerability) => string }[] = [
  { key: "cve", label: "CVE", of: (v) => v.cve_id },
  { key: "application", label: "Application", of: (v) => v.application ?? v.application_id ?? "—" },
  { key: "component", label: "Component", of: (v) => `${v.component}${v.product ? ` (${v.product} ${v.installed_version ?? ""})` : ""}` },
  { key: "server", label: "Server", of: (v) => v.hostname ?? v.server_id ?? "—" },
];

function CveDetail({ c }: { c: ThreatIntelCve }) {
  return (
    <div className="space-y-1 py-1.5 text-[11.5px] text-slate-700">
      <div>
        <span className="text-muted-foreground">Mapping: </span>
        {c.mapping_reason}
      </div>
      {c.kev_statement && <div className="text-red-900"><span className="font-medium">KEV: </span>{c.kev_statement}{c.kev?.required_action ? ` Required action: ${c.kev.required_action}` : ""}</div>}
      {c.epss_statement && <div className="text-amber-900"><span className="font-medium">EPSS: </span>{c.epss_statement}</div>}
      {c.note && <div className="font-medium text-red-800">{c.note}</div>}
      <div className="flex flex-wrap gap-3">
        {c.kev && <a className="text-blue-700 hover:underline" href={c.kev.url} target="_blank" rel="noreferrer">CISA KEV entry</a>}
        {c.epss && <a className="text-blue-700 hover:underline" href={c.epss.url} target="_blank" rel="noreferrer">FIRST EPSS scores</a>}
        <a className="text-blue-700 hover:underline" href={c.nvd_url} target="_blank" rel="noreferrer">NVD record</a>
        {c.epss?.trend?.prior_90d && (
          <span className="text-muted-foreground">
            EPSS history: {pct(c.epss.trend.prior_90d.epss)} ({c.epss.trend.prior_90d.date}) → {c.epss.trend.prior_30d ? `${pct(c.epss.trend.prior_30d.epss)} (${c.epss.trend.prior_30d.date}) → ` : ""}
            {pct(c.epss.epss)} ({c.epss.date})
          </span>
        )}
      </div>
    </div>
  );
}

/** Drill-down from the signal to applications, components, servers and individual CVEs, with the evidence per vulnerability. */
function DrillDown({ ti }: { ti: ThreatIntel }) {
  const [by, setBy] = React.useState<Grouping>("cve");
  const [open, setOpen] = React.useState<string | null>(null);
  const g = GROUPS.find((x) => x.key === by)!;
  const cves = Object.fromEntries(ti.cves.map((c) => [c.cve_id, c]));
  const groups = React.useMemo(() => {
    const m = new Map<string, ThreatIntelVulnerability[]>();
    for (const v of ti.vulnerabilities) m.set(g.of(v), [...(m.get(g.of(v)) ?? []), v]);
    return [...m.entries()]
      .map(([name, vs]) => ({
        name, vs,
        kev: vs.filter((v) => v.kev_listed).length,
        maxEpss: Math.max(-1, ...vs.map((v) => v.epss ?? -1)),
        enriched: vs.filter((v) => v.mapping_status === "mapped").length,
      }))
      .sort((a, b) => b.kev - a.kev || b.maxEpss - a.maxEpss || b.vs.length - a.vs.length);
  }, [ti.vulnerabilities, by]);
  return (
    <div data-testid="ti-drilldown" className="mt-2">
      <div className="flex flex-wrap items-center gap-1 text-[11.5px]">
        <span className="mr-1 text-muted-foreground">Group by</span>
        {GROUPS.map((x) => (
          <button key={x.key} type="button" onClick={() => { setBy(x.key); setOpen(null); }}
            className={cn("rounded-md border px-2 py-0.5", by === x.key ? "border-slate-900 bg-slate-900 text-white" : "bg-white text-slate-700 hover:bg-slate-50")}>
            {x.label}
          </button>
        ))}
      </div>
      <table className="mt-1.5 w-full text-left text-[12px]">
        <thead className="text-[11px] text-muted-foreground">
          <tr>
            <th className="py-0.5 font-medium">{g.label}</th>
            <th className="py-0.5 text-right font-medium">Open findings</th>
            <th className="py-0.5 text-right font-medium">KEV</th>
            <th className="py-0.5 text-right font-medium">Max EPSS</th>
            <th className="py-0.5 font-medium pl-3">Status</th>
          </tr>
        </thead>
        <tbody>
          {groups.slice(0, 30).map((row) => {
            const c = by === "cve" ? cves[row.name] : undefined;
            const isOpen = open === row.name;
            return (
              <React.Fragment key={row.name}>
                <tr className="cursor-pointer border-t hover:bg-slate-50" onClick={() => setOpen(isOpen ? null : row.name)} data-testid="ti-group">
                  <td className="py-1 pr-2">
                    <ChevronDown className={cn("mr-1 inline size-3 text-slate-400 transition-transform", !isOpen && "-rotate-90")} />
                    <span className={cn(by === "cve" && "font-mono")}>{row.name}</span>
                    {c?.kev?.ransomware && <Tip content="CISA: known to be used in ransomware campaigns"><Skull className="ml-1 inline size-3 text-red-700" /></Tip>}
                  </td>
                  <td className="py-1 text-right tabular-nums">{row.vs.length}</td>
                  <td className="py-1 text-right tabular-nums">{row.kev || "—"}</td>
                  <td className="py-1 text-right tabular-nums">{row.maxEpss >= 0 ? pct(row.maxEpss) : "—"}</td>
                  <td className="py-1 pl-3 text-[11px]">
                    {row.enriched ? <span className="text-emerald-700">enriched</span>
                      : <span className="text-slate-500">{MAPPING_TEXT[row.vs[0]?.mapping_status] ?? "not enriched"}</span>}
                  </td>
                </tr>
                {isOpen && (
                  <tr>
                    <td colSpan={5} className="bg-slate-50/70 px-3 pb-2">
                      {c && <CveDetail c={c} />}
                      <table className="mt-1 w-full text-[11.5px]">
                        <thead className="text-[10.5px] text-muted-foreground">
                          <tr>
                            <th className="text-left font-medium">Finding</th>
                            <th className="text-left font-medium">CVE</th>
                            <th className="text-left font-medium">Application</th>
                            <th className="text-left font-medium">Server</th>
                            <th className="text-left font-medium">Severity</th>
                            <th className="text-right font-medium">Age</th>
                            <th className="text-right font-medium">EPSS</th>
                          </tr>
                        </thead>
                        <tbody>
                          {row.vs.slice(0, 25).map((v) => (
                            <tr key={v.vulnerability_id} className="border-t border-slate-200/70" data-testid="ti-vuln">
                              <td className="py-0.5 font-mono">{v.vulnerability_id}</td>
                              <td className="py-0.5 font-mono">
                                {v.cve_id}
                                {v.kev_listed && <Badge variant="red" className="ml-1 py-0 text-[9.5px]">KEV</Badge>}
                              </td>
                              <td className="py-0.5">
                                {v.application}
                                {v.internet_facing && <span className="ml-1 text-[10px] text-slate-500">internet-facing</span>}
                                {v.criticality === "critical" && <span className="ml-1 text-[10px] text-slate-500">critical</span>}
                              </td>
                              <td className="py-0.5">{v.hostname ?? "—"}</td>
                              <td className="py-0.5">{v.severity} {v.cvss_score ?? ""}</td>
                              <td className={cn("py-0.5 text-right tabular-nums", v.is_overdue && "text-red-700")}>{v.age_days}d{v.is_overdue ? " overdue" : ""}</td>
                              <td className="py-0.5 text-right tabular-nums">{v.epss !== null && v.epss !== undefined ? pct(v.epss) : "—"} <Trend direction={v.epss_trend} /></td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {row.vs.length > 25 && <p className="mt-0.5 text-[10.5px] text-muted-foreground">and {row.vs.length - 25} more</p>}
                    </td>
                  </tr>
                )}
              </React.Fragment>
            );
          })}
        </tbody>
      </table>
      {ti.vulnerabilities_truncated && <p className="mt-1 text-[10.5px] text-muted-foreground">Showing the first {ti.vulnerabilities.length} findings with threat intelligence.</p>}
    </div>
  );
}

/** KEV and EPSS evidence behind a signal: confirmed exploitation and estimated likelihood, kept apart, with why the priority changed. */
export function ThreatIntelBlock({ ti, className }: { ti: ThreatIntel; className?: string }) {
  const [drill, setDrill] = React.useState(false);
  const s = ti.summary;
  const notEnriched = Object.entries(s.not_enriched ?? {}).filter(([, n]) => n);
  const limits = ti.limitations ?? [];
  if (!s.enriched_vulnerabilities && !notEnriched.length && !limits.length) return null;
  const kevState = ti.freshness?.cisa_kev?.state;
  const kevCves = ti.cves.filter((c) => c.enriched && c.kev?.listed);
  const epssCves = ti.cves.filter((c) => c.enriched && !c.kev?.listed && c.epss && c.epss.tier !== "low");
  const lowEpssKev = kevCves.filter((c) => c.epss?.tier === "low");
  const p = ti.priority;
  return (
    <div data-testid="threat-intel" className={cn("mt-3 rounded-md border border-slate-200 bg-slate-50/40 px-3 py-2.5 text-[12.5px] text-slate-700", className)}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="flex items-center gap-1 font-medium text-slate-900">
          <ShieldAlert className="size-3.5" /> Threat intelligence
        </span>
        <span className="text-[11.5px] text-muted-foreground">
          {s.enriched_vulnerabilities} of {s.open_vulnerabilities} {ti.scope} matched to KEV or EPSS
        </span>
        {p.uplift > 0 ? (
          <Tip content={p.rule}>
            <Badge variant="red" data-testid="ti-priority">Priority {Math.round(p.before)} → {Math.round(p.after)} (+{Math.round(p.uplift)})</Badge>
          </Tip>
        ) : (
          <Badge variant="outline" data-testid="ti-priority">Priority unchanged</Badge>
        )}
      </div>

      {limits.length > 0 && (
        <div data-testid="ti-limitations" role="note" className="mt-2 flex gap-2 rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-[11.5px] text-amber-950">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-600" />
          <div>
            <span className="font-medium">Threat intelligence is incomplete. </span>
            {limits.join(" ")} Missing or out-of-date intelligence is not treated as evidence that a finding is not exploited.
          </div>
        </div>
      )}

      {(kevCves.length > 0 || epssCves.length > 0) && (
        <div className="mt-2 grid gap-2 md:grid-cols-2">
          <div data-testid="ti-kev" className="rounded-md border border-red-200 bg-red-50/60 px-2.5 py-2">
            <div className="flex items-center gap-1 text-[12px] font-medium text-red-900">
              <ShieldAlert className="size-3.5" /> Confirmed exploitation in the wild (CISA KEV)
            </div>
            {kevCves.length ? (
              <ul className="mt-1 space-y-0.5 text-[11.5px]">
                {kevCves.slice(0, 5).map((c) => (
                  <li key={c.cve_id}>
                    <a href={c.kev!.url} target="_blank" rel="noreferrer" className="font-mono text-red-900 hover:underline">{c.cve_id}</a>{" "}
                    {c.kev!.name ?? c.title}: on KEV since {c.kev!.date_added}; {c.open_vulnerabilities} open on {c.application_count} app{c.application_count === 1 ? "" : "s"}
                    {c.kev!.ransomware && <Badge variant="red" className="ml-1 py-0 text-[10px]"><Skull className="size-3" /> ransomware use known</Badge>}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-[11.5px] text-slate-500">
                {kevState && kevState !== "current" && kevState !== "failed"
                  ? "No open finding is on the stored KEV data, which is not current."
                  : "None of the open findings is on KEV."}
              </p>
            )}
            <p className="mt-1 text-[10.5px] text-red-900/70">{ti.interpretation.kev}</p>
          </div>
          <div data-testid="ti-epss" className="rounded-md border border-amber-200 bg-amber-50/60 px-2.5 py-2">
            <div className="flex items-center gap-1 text-[12px] font-medium text-amber-900">
              <Gauge className="size-3.5" /> Estimated likelihood of exploitation activity (FIRST EPSS, next 30 days)
            </div>
            {epssCves.length ? (
              <ul className="mt-1 space-y-0.5 text-[11.5px]">
                {epssCves.slice(0, 5).map((c) => (
                  <li key={c.cve_id}>
                    <a href={c.epss!.url} target="_blank" rel="noreferrer" className="font-mono text-amber-900 hover:underline">{c.cve_id}</a>{" "}
                    EPSS {pct(c.epss!.epss)} (percentile {pct(c.epss!.percentile, 0)}, {c.epss!.date}) <Trend direction={c.epss!.trend?.direction} />; {c.open_vulnerabilities} open
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-[11.5px] text-slate-500">No other open finding has an EPSS score of 10% or more.</p>
            )}
            {lowEpssKev.length > 0 && (
              <p className="mt-1 text-[11px] font-medium text-red-800">
                {lowEpssKev.map((c) => c.cve_id).join(", ")}: EPSS is low, but {lowEpssKev.length === 1 ? "it stays" : "they stay"} prioritised because exploitation is confirmed by KEV.
              </p>
            )}
            <p className="mt-1 text-[10.5px] text-amber-900/70">{ti.interpretation.epss}</p>
          </div>
        </div>
      )}

      <p className="mt-2 text-[12px]">{ti.statement}</p>
      {p.reasons.length > 0 && (
        <ul data-testid="ti-reasons" className="mt-1 space-y-0.5 text-[11.5px]">
          {p.reasons.map((r) => (
            <li key={r.factor} className="flex gap-2">
              <span className="w-8 shrink-0 text-right font-semibold tabular-nums text-red-700">+{r.points}</span>
              <span>{r.reason}</span>
            </li>
          ))}
          {p.capped && <li className="pl-10 text-[11px] text-muted-foreground">The total is capped at 25 points.</li>}
        </ul>
      )}
      {ti.recommended_action && (
        <div className="mt-2 flex gap-2 rounded-md border border-red-100 bg-white px-2.5 py-1.5 text-[12px] text-slate-800">
          <Target className="mt-0.5 size-3.5 shrink-0 text-red-600" />
          <div><span className="font-medium">Threat-informed next action: </span>{ti.recommended_action}</div>
        </div>
      )}
      {notEnriched.length > 0 && (
        <p className="mt-1.5 text-[11px] text-slate-500" data-testid="ti-not-enriched">
          Not enriched: {notEnriched.map(([k, n]) => `${n} finding${n === 1 ? "" : "s"} where the ${MAPPING_TEXT[k] ?? k}`).join("; ")}. Their CVEs appear in
          KEV or EPSS, but they are not confirmed to affect the installed product and version.
        </p>
      )}
      <SourceLine ti={ti} />
      {ti.vulnerabilities.length > 0 && (
        <>
          <button type="button" onClick={() => setDrill((d) => !d)} aria-expanded={drill}
            className="mt-2 inline-flex items-center gap-1 text-[11.5px] font-medium text-slate-600 hover:text-slate-900">
            <ChevronDown className={cn("size-3.5 transition-transform", !drill && "-rotate-90")} />
            Evidence per vulnerability: by CVE, application, component or server ({ti.vulnerabilities.length})
          </button>
          {drill && <DrillDown ti={ti} />}
        </>
      )}
    </div>
  );
}

export function ThreatIntelDetail({ insight }: { insight: Insight }) {
  return insight.threat_intel ? <ThreatIntelBlock ti={insight.threat_intel} /> : null;
}
