/* Interactive views for conversational exploration: ranked tables, application profiles and comparisons.
   Actions (drill down, compare selected) are sent back to the chat as follow-up questions, so every step of the
   exploration stays in the conversation, with its own plan, queries and trace. */
import * as React from "react";
import { ArrowRight, BarChart3, Database, Globe, GitCompare, ListOrdered, Lock, Search, ShieldAlert, Sigma, Users } from "lucide-react";
import type { ComparisonView, Driver, FigureDrill, EntityProfileView, ExplorationView, RankedTableView, ViewQuery, ViewStep } from "@shared/types";
import { Badge, Button, Section, Table, TBody, TD, TH, THead, TR, Tabs, TabsContent, TabsList, TabsTrigger, Tip } from "@shared/components/ui";
import { ClassificationBadge, DataTable, SeverityBadge, SqlBlock } from "@shared/components/common";
import { BarSeriesChart, LineSeriesChart } from "@shared/components/charts";
import { CHART_COLORS, SEVERITY_COLORS, cn, formatValue } from "@shared/lib/utils";
import { ContextChips, SecurityContextPanel } from "@shared/components/context/SecurityContext";

type Ask = (question: string) => void;

/** A number that opens as its records: the same selection that counted it, asked as a follow-up in the chat. */
function DrillNumber({ drill, onAsk, busy, children, className }: { drill?: FigureDrill | null; onAsk: Ask; busy: boolean; children: React.ReactNode; className?: string }) {
  if (!drill || drill.count === 0) return <span className={className}>{children}</span>;
  const what = drill.count_of ? `the ${drill.count} ${drill.count_of}: ${drill.noun}` : `the ${drill.count} ${drill.noun}`;
  return (
    <Tip content={`Show ${what}`}>
      <button type="button" data-testid={`drill-${drill.id}`} disabled={busy} onClick={() => onAsk(drill.question)}
        className={cn("cursor-pointer rounded-sm underline decoration-dotted decoration-1 underline-offset-[3px] hover:text-blue-700 hover:decoration-solid disabled:cursor-default disabled:opacity-60", className)}>
        {children}
      </button>
    </Tip>
  );
}

export function ExplorationViewCard({ view, onAsk, busy }: { view: ExplorationView; onAsk: Ask; busy: boolean }) {
  switch (view.type) {
    case "ranked_table":
      return <RankedTable view={view} onAsk={onAsk} busy={busy} />;
    case "entity_profile":
      return <EntityProfile view={view} onAsk={onAsk} busy={busy} />;
    case "comparison":
      return <Comparison view={view} onAsk={onAsk} busy={busy} />;
    default:
      return null;
  }
}

/* ------------------------------------------------------------------ shared bits */
function Frame({ icon, kicker, title, meta, children, footer }: { icon: React.ReactNode; kicker: string; title: string; meta?: React.ReactNode; children: React.ReactNode; footer?: React.ReactNode }) {
  return (
    <div className="overflow-hidden rounded-lg border bg-white shadow-[var(--shadow-card)]">
      <div className="flex flex-wrap items-start gap-3 border-b px-4 py-3">
        <div className="grid size-8 shrink-0 place-items-center rounded-md bg-blue-50 text-blue-700 [&_svg]:size-4">{icon}</div>
        <div className="min-w-0 flex-1">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-blue-700">{kicker}</div>
          <div className="text-[14px] font-semibold text-slate-900">{title}</div>
        </div>
        {meta && <div className="text-right text-[11px] text-muted-foreground">{meta}</div>}
      </div>
      <div className="space-y-4 px-4 py-3">{children}</div>
      {footer && <div className="border-t">{footer}</div>}
    </div>
  );
}

function ScoreBar({ value, className, compact }: { value: number; className?: string; compact?: boolean }) {
  const tone = value >= 75 ? "bg-red-600" : value >= 55 ? "bg-orange-500" : value >= 35 ? "bg-amber-400" : "bg-green-600";
  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div className={cn("h-1.5 overflow-hidden rounded-full bg-slate-100", compact ? "w-12" : "w-20")}>
        <div className={cn("h-full rounded-full", tone)} style={{ width: `${Math.max(2, Math.min(100, value))}%` }} />
      </div>
      <span className="w-9 text-right text-[12px] font-semibold tabular-nums text-slate-900">{value.toFixed(0)}</span>
    </div>
  );
}

function CriticalityBadge({ value }: { value?: string }) {
  const v = (value ?? "").toLowerCase();
  const variant = v === "critical" ? "red" : v === "high" ? "orange" : v === "medium" ? "amber" : "secondary";
  return (
    <Badge variant={variant as any} title="Business criticality">
      {value}
    </Badge>
  );
}

function Exposure({ internet }: { internet: boolean }) {
  return internet ? (
    <Badge variant="outline" title="Internet-facing">
      <Globe className="size-3" /> internet-facing
    </Badge>
  ) : (
    <Badge variant="secondary" title="Internal only">
      <Lock className="size-3" /> internal
    </Badge>
  );
}

function Evidence({ queries, steps }: { queries?: ViewQuery[]; steps?: ViewStep[] }) {
  if (!queries?.length && !steps?.length) return null;
  return (
    <Section title="Evidence: SQL and analysis steps" icon={<Database />} count={`${queries?.length ?? 0} queries · ${steps?.length ?? 0} analysis steps`}>
      <div className="space-y-3">
        {(steps ?? []).length > 0 && (
          <ol className="space-y-1.5 text-xs text-slate-700">
            {steps!.map((s, i) => (
              <li key={i} className="flex gap-2">
                <Badge variant={s.type === "python" ? "violet" : "blue"}>{s.type === "python" ? "pandas" : s.type}</Badge>
                <span>
                  <span className="font-medium">{s.name}.</span> {s.detail}
                </span>
              </li>
            ))}
          </ol>
        )}
        {(queries ?? []).map((q, i) => (
          <SqlBlock key={i} sql={q.sql} title={q.purpose} meta={q.rows !== undefined ? `${q.rows} rows · validated, read-only` : "validated, read-only"} maxHeight={180} />
        ))}
      </div>
    </Section>
  );
}

function DriverList({ drivers, max, stacked }: { drivers: Driver[]; max: number; stacked?: boolean }) {
  if (stacked)
    return (
      <ul className="space-y-2">
        {drivers.map((d) => (
          <li key={d.factor} className="text-[12px] leading-snug text-slate-700">
            {d.text}
            <div className="mt-1 flex items-center gap-2">
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                <div className="h-full rounded-full bg-blue-600" style={{ width: `${(d.contribution / Math.max(max, 1)) * 100}%` }} />
              </div>
              <span className="text-[11px] tabular-nums text-muted-foreground">+{d.contribution.toFixed(0)} pts</span>
            </div>
          </li>
        ))}
      </ul>
    );
  return (
    <ul className="space-y-1.5">
      {drivers.map((d) => (
        <li key={d.factor} className="text-[12.5px]">
          <div className="flex items-center gap-2">
            <div className="h-1.5 w-16 shrink-0 overflow-hidden rounded-full bg-slate-100">
              <div className="h-full rounded-full bg-blue-600" style={{ width: `${(d.contribution / Math.max(max, 1)) * 100}%` }} />
            </div>
            <span className="w-10 shrink-0 text-right text-[11px] tabular-nums text-muted-foreground">+{d.contribution.toFixed(0)}</span>
            <span className="text-slate-700">{d.text}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

/* ------------------------------------------------------------------ ranked table */
function RankedTable({ view, onAsk, busy }: { view: RankedTableView; onAsk: Ask; busy: boolean }) {
  const [selected, setSelected] = React.useState<string[]>([]);
  const toggle = (name: string) => setSelected((s) => (s.includes(name) ? s.filter((x) => x !== name) : s.length >= 6 ? s : [...s, name]));
  const chartData = view.rows.map((r) => ({ name: r.name, ...r.groups }));
  return (
    <Frame
      icon={<ListOrdered />}
      kicker={`Enterprise ranking · ${view.lens_label}`}
      title={view.title}
      meta={
        <>
          {view.population} applications scored
          <br />
          data as of {view.as_of}
        </>
      }
      footer={<Evidence queries={view.queries} steps={view.analysis_steps} />}
    >
      <p className="text-[12.5px] text-slate-600">{view.lens_description} Select an application to drill in, or tick up to six to compare them.</p>
      <div className="overflow-auto rounded-md border">
        <Table>
          <THead>
            <TR>
              <TH className="w-8" />
              <TH className="w-8">#</TH>
              <TH>Application</TH>
              <TH>Score</TH>
              {view.columns.map((c) => (
                <TH key={c.key} className="whitespace-nowrap text-right">
                  <Tip content={`${c.label}. Enterprise median: ${formatValue(view.medians[c.key], c.format)}`}>
                    <span className="cursor-help border-b border-dotted border-slate-300">{c.short ?? c.label}</span>
                  </Tip>
                </TH>
              ))}
            </TR>
          </THead>
          <TBody>
            {view.rows.map((r) => (
              <TR key={r.id} className={cn(selected.includes(r.name) && "bg-blue-50/60")}>
                <TD>
                  <input type="checkbox" aria-label={`Select ${r.name}`} className="size-3.5 accent-blue-600" checked={selected.includes(r.name)} onChange={() => toggle(r.name)} />
                </TD>
                <TD className="font-semibold tabular-nums text-slate-500">{r.rank}</TD>
                <TD className="min-w-[200px] max-w-[260px] whitespace-normal">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button className="inline-flex items-center gap-1 text-left font-medium text-blue-700 hover:underline disabled:opacity-60" disabled={busy} onClick={() => onAsk(`Drill into ${r.name}`)} title={`Drill into ${r.name}`}>
                      {r.name} <ArrowRight className="size-3" />
                    </button>
                    <CriticalityBadge value={r.criticality} />
                    {r.internet_facing && <Globe className="size-3.5 text-slate-500" aria-label="internet-facing" />}
                  </div>
                  <div className="text-[11px] text-muted-foreground">{r.business_unit}</div>
                  {r.drivers[0] && <div className="mt-0.5 text-[11.5px] leading-snug text-slate-600">{r.drivers[0].text}</div>}
                  <ContextChips context={r.context} adjustments={r.context_adjustments} className="mt-1" />
                </TD>
                <TD>
                  {r.base_score !== undefined && r.base_score !== r.score ? (
                    <Tip content={`Base score ${r.base_score} plus ${r.score - r.base_score} priority points from approved security context rules`}>
                      <div className="cursor-help">
                        <ScoreBar value={r.score} compact />
                        <div className="text-[10.5px] text-blue-700">{r.base_score} → {r.score}</div>
                      </div>
                    </Tip>
                  ) : (
                    <ScoreBar value={r.score} compact />
                  )}
                </TD>
                {view.columns.map((c) => {
                  const v = r.metrics[c.key];
                  const med = view.medians[c.key];
                  const worse = v !== null && med !== null && (c.key === "remediation_rate" ? v < med : v > med);
                  return (
                    <TD key={c.key} className={cn("text-right tabular-nums", worse ? "font-semibold text-red-700" : "text-slate-700")}>
                      <DrillNumber drill={r.drill?.[c.key]} onAsk={onAsk} busy={busy}>{formatValue(v, c.format)}</DrillNumber>
                    </TD>
                  );
                })}
              </TR>
            ))}
          </TBody>
        </Table>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={busy || selected.length < 2} onClick={() => onAsk(`Compare ${selected.join(", ")} and explain why they are considered high risk`)}>
          <GitCompare /> Compare selected ({selected.length})
        </Button>
        {selected.length > 0 && (
          <Button size="sm" variant="ghost" onClick={() => setSelected([])}>
            Clear
          </Button>
        )}
        <span className="text-[11px] text-muted-foreground">Red values are worse than the enterprise median.</span>
      </div>
      <div>
        <div className="mb-1 text-[12px] font-medium text-slate-700">What each score is made of (weighted points out of 100)</div>
        <BarSeriesChart data={chartData} x="name" series={view.groups.map((g) => ({ key: g, label: g }))} stacked horizontal height={Math.max(160, 34 * view.rows.length + 60)} />
      </div>
      <SecurityContextPanel block={view.security_context} />
      <Section title="How the score is built" icon={<Sigma />}>
        <div className="space-y-2 text-xs text-slate-600">
          <p>Each factor is compared with the whole estate (value divided by the enterprise 90th percentile, capped at 1; rates are used as they are), multiplied by its weight and summed to a score out of 100.</p>
          <div className="flex flex-wrap gap-1">
            {view.factors.map((f) => (
              <Badge key={f.key} variant="outline">
                {f.label} <span className="text-slate-400">· {(f.weight * 100).toFixed(0)}%</span>
              </Badge>
            ))}
          </div>
        </div>
      </Section>
    </Frame>
  );
}

/* ------------------------------------------------------------------ application profile */
function EntityProfile({ view, onAsk, busy }: { view: EntityProfileView; onAsk: Ask; busy: boolean }) {
  const e = view.entity;
  const { risk, remediation } = view.lenses;
  const maxContribution = Math.max(...risk.drivers.map((d) => d.contribution), ...remediation.drivers.map((d) => d.contribution), 1);
  const excluded = view.excluded_domains ?? [];
  const noSoc = excluded.some((x) => x.domain === "soc");
  const noTprm = excluded.some((x) => x.domain === "third_party");
  return (
    <Frame
      icon={<Search />}
      kicker="Application drill-down"
      title={e.name}
      meta={
        <>
          {e.id}
          <br />
          data as of {view.as_of}
        </>
      }
      footer={<Evidence queries={view.queries} steps={view.analysis_steps} />}
    >
      <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-slate-600">
        <Badge variant="secondary">{e.business_unit}</Badge>
        <CriticalityBadge value={e.criticality} />
        <Exposure internet={e.internet_facing} />
        <Badge variant="outline">{e.environment}</Badge>
        <ContextChips context={e.context} />
        {e.owner && (
          <span className="ml-1 inline-flex items-center gap-1">
            <Users className="size-3.5 text-slate-400" /> {e.owner}
            {e.team ? ` · ${e.team}` : ""}
          </span>
        )}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {[risk, remediation].map((l) => (
          <div key={l.label} className="rounded-md border bg-slate-50/60 px-3 py-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[12px] font-medium text-slate-600">{l.label}</span>
              <Badge variant={l.rank <= 10 ? "red" : l.rank <= 25 ? "amber" : "secondary"}>
                #{l.rank} of {l.of}
              </Badge>
            </div>
            <ScoreBar value={l.score} className="mt-1.5" />
          </div>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        {view.kpis.map((k) => (
          <div key={k.key} className="rounded-md border px-3 py-2">
            <div className="truncate text-[11px] text-muted-foreground" title={k.label}>
              {k.label}
            </div>
            <div className={cn("text-[17px] font-semibold tabular-nums", k.worse ? "text-red-700" : "text-slate-900")}>
              <DrillNumber drill={k.drill} onAsk={onAsk} busy={busy}>{formatValue(k.value, k.format)}</DrillNumber>
            </div>
            <div className="text-[11px] text-muted-foreground">
              median {formatValue(k.median, k.format)}
              {k.drill && k.drill.count > 0 && k.format !== "int" && <span> · {k.drill.count} records</span>}
            </div>
          </div>
        ))}
      </div>
      {excluded.length > 0 && (
        <p data-testid="excluded-domains" className="text-[11.5px] text-slate-500">
          Vulnerability Management only: {excluded.map((x) => x.what).join(" and ")} belong to other domains and are not included unless you expand the analysis.
        </p>
      )}
      <Tabs defaultValue="drivers">
        <TabsList className="flex-wrap">
          <TabsTrigger value="drivers">Risks and signals</TabsTrigger>
          <TabsTrigger value="vulns">Vulnerabilities ({view.summary.open_vulns})</TabsTrigger>
          <TabsTrigger value="trend">Trend and aging</TabsTrigger>
          <TabsTrigger value="findings">Findings ({view.findings.length})</TabsTrigger>
          {!noSoc && <TabsTrigger value="incidents">Incidents ({view.summary.incidents_365 ?? view.incidents.length})</TabsTrigger>}
          <TabsTrigger value="deps">{noTprm ? "Servers" : "Servers and third parties"}</TabsTrigger>
        </TabsList>
        <TabsContent value="drivers" className="space-y-4 pt-3">
          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <div className="mb-1.5 text-[12px] font-semibold text-slate-800">Why it is a security concern</div>
              <DriverList drivers={risk.drivers} max={maxContribution} />
            </div>
            <div>
              <div className="mb-1.5 text-[12px] font-semibold text-slate-800">Why remediation is failing</div>
              <DriverList drivers={remediation.drivers} max={maxContribution} />
            </div>
          </div>
          <div>
            <div className="mb-1.5 text-[12px] font-semibold text-slate-800">Contributing signals (where it stands out from the estate)</div>
            {view.signals.length ? (
              <ul className="space-y-1.5">
                {view.signals.map((s) => (
                  <li key={s.factor} className="flex items-start gap-2 text-[12.5px] text-slate-700">
                    <ClassificationBadge value={s.classification} />
                    <span>
                      {s.text[0].toUpperCase() + s.text.slice(1)}. <span className="text-muted-foreground">{s.detection[0].toUpperCase() + s.detection.slice(1)}.</span>
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-muted-foreground">No metric is above the estate's 75th percentile.</p>
            )}
          </div>
        </TabsContent>
        <TabsContent value="vulns" className="pt-3">
          <DataTable
            columns={["severity", "cve", "title", "cvss", "age_days", "overdue_days", "server", "recurrence"]}
            rows={view.vulnerabilities}
            maxRows={25}
            emptyText="No open vulnerabilities"
            render={(c, v) => (c === "severity" ? <SeverityBadge severity={v} /> : c === "overdue_days" ? <span className={v > 0 ? "font-semibold text-red-700" : ""}>{v || "—"}</span> : c === "recurrence" ? (v ? "yes" : "") : formatCellish(v))}
          />
        </TabsContent>
        <TabsContent value="trend" className="grid gap-4 pt-3 md:grid-cols-2">
          <div>
            <div className="mb-1 text-[12px] font-medium text-slate-700">Found vs remediated per month, and open backlog</div>
            <LineSeriesChart data={view.trend} series={[{ key: "found", label: "Found" }, { key: "remediated", label: "Remediated" }, { key: "open_backlog", label: "Open backlog", dashed: true, color: "#64748b" }]} height={210} />
          </div>
          <div>
            <div className="mb-1 text-[12px] font-medium text-slate-700">Age of open vulnerabilities by severity</div>
            <BarSeriesChart data={view.aging} x="bucket" stacked height={210} series={["critical", "high", "medium", "low"].map((s) => ({ key: s, label: s, color: SEVERITY_COLORS[s] }))} />
          </div>
        </TabsContent>
        <TabsContent value="findings" className="pt-3">
          <DataTable columns={["severity", "title", "source", "found", "age_days"]} rows={view.findings} emptyText="No open findings" render={(c, v) => (c === "severity" ? <SeverityBadge severity={v} /> : formatCellish(v))} />
        </TabsContent>
        <TabsContent value="incidents" className="pt-3">
          <p className="mb-2 text-[11px] text-muted-foreground">Most recent {view.incidents.length} of {view.summary.incidents_365 ?? view.incidents.length} incidents in the last year that involved this application's servers.</p>
          <DataTable columns={["occurred", "severity", "title", "category", "status", "host"]} rows={view.incidents} emptyText="No incidents linked in the last year" render={(c, v) => (c === "severity" ? <SeverityBadge severity={v} /> : formatCellish(v))} />
        </TabsContent>
        <TabsContent value="deps" className="space-y-3 pt-3">
          <DataTable columns={["server_id", "hostname", "environment", "datacenter", "criticality"]} rows={view.servers} emptyText="No servers linked" />
          {!noTprm && <DataTable columns={["vendor_name", "risk_rating", "current_risk_score", "service_name", "dependency_level"]} rows={view.third_parties} emptyText="No third parties linked" />}
          {view.exceptions.length > 0 && <DataTable columns={["exception_id", "vulnerability_id", "reason", "status", "expires_at"]} rows={view.exceptions} />}
        </TabsContent>
      </Tabs>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" disabled={busy} onClick={() => onAsk(`Compare ${e.name} with the other top applications`)}>
          <GitCompare /> Compare with the other top applications
        </Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={() => onAsk(`Show the top applications in ${e.business_unit}`)}>
          <ListOrdered /> Top applications in {e.business_unit}
        </Button>
      </div>
      <SecurityContextPanel block={view.security_context} />
    </Frame>
  );
}

function formatCellish(v: any) {
  if (v === null || v === undefined || v === "") return "—";
  return typeof v === "number" ? (Number.isInteger(v) ? v.toLocaleString() : v.toFixed(1)) : String(v);
}

/* ------------------------------------------------------------------ comparison */
function Comparison({ view, onAsk, busy }: { view: ComparisonView; onAsk: Ask; busy: boolean }) {
  const ents = view.entities;
  const max = Math.max(...ents.flatMap((e) => e.why.map((d) => d.contribution)), 1);
  return (
    <Frame icon={<GitCompare />} kicker="Comparison" title={view.title} meta={<>data as of {view.as_of}</>} footer={<Evidence queries={view.queries} steps={view.analysis_steps} />}>
      {view.shared.length > 0 && (
        <div className="rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-[12.5px] text-amber-900">
          <div className="mb-0.5 flex items-center gap-1.5 font-semibold">
            <ShieldAlert className="size-3.5" /> Shared weaknesses
          </div>
          <div>{view.shared_summary}</div>
        </div>
      )}
      <div className={cn("grid gap-3", ents.length <= 2 ? "md:grid-cols-2" : ents.length === 3 ? "md:grid-cols-3" : "md:grid-cols-2 xl:grid-cols-3")}>
        {ents.map((e, i) => (
          <div key={e.id} className="rounded-md border px-3 py-2.5">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-1.5 font-semibold text-slate-900">
                  <span className="size-2.5 rounded-sm" style={{ background: CHART_COLORS[i % CHART_COLORS.length] }} />
                  {e.name}
                </div>
                <div className="text-[11px] text-muted-foreground">
                  {e.business_unit} · {e.criticality}
                  {e.internet_facing ? " · internet-facing" : ""}
                </div>
              </div>
              <Tip content={`Drill into ${e.name}`}>
                <Button size="icon-sm" variant="ghost" disabled={busy} onClick={() => onAsk(`Drill into ${e.name}`)} aria-label={`Drill into ${e.name}`}>
                  <ArrowRight />
                </Button>
              </Tip>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-2 text-[11px] text-muted-foreground">
              <div>
                Security concern <span className="font-semibold text-slate-800">#{e.ranks.risk}</span>
                <ScoreBar value={e.scores.risk} />
              </div>
              <div>
                Remediation failure <span className="font-semibold text-slate-800">#{e.ranks.remediation}</span>
                <ScoreBar value={e.scores.remediation} />
              </div>
            </div>
            <ContextChips context={e.context} className="mt-1.5" />
            <div className="mt-2 text-[12px] font-medium text-slate-700">Why it is high risk</div>
            <DriverList drivers={e.why} max={max} stacked />
          </div>
        ))}
      </div>
      <div>
        <div className="mb-1 text-[12px] font-medium text-slate-700">What each security-concern score is made of (weighted points out of 100)</div>
        <BarSeriesChart data={view.chart} x="name" series={view.chart_series.map((g) => ({ key: g, label: g }))} stacked horizontal height={Math.max(150, 40 * ents.length + 70)} />
      </div>
      <div className="overflow-auto rounded-md border">
        <Table>
          <THead>
            <TR>
              <TH>Metric</TH>
              {ents.map((e) => (
                <TH key={e.id} className="text-right">
                  {e.name}
                </TH>
              ))}
              <TH className="text-right text-muted-foreground">Enterprise median</TH>
            </TR>
          </THead>
          <TBody>
            {view.matrix.map((row) => (
              <TR key={row.factor}>
                <TD className="text-slate-700">{row.label}</TD>
                {row.values.map((v, i) => (
                  <TD key={i} className={cn("text-right tabular-nums", v !== null && v === row.worst && ents.length > 1 ? "font-semibold text-red-700" : "text-slate-700")}>
                    <DrillNumber drill={row.drill?.[i]} onAsk={onAsk} busy={busy}>{formatValue(v, row.format === "score" ? undefined : row.format)}</DrillNumber>
                  </TD>
                ))}
                <TD className="text-right tabular-nums text-muted-foreground">{formatValue(row.median, row.format === "score" ? undefined : row.format)}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
      </div>
      <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
        <BarChart3 className="size-3.5" /> Red marks the worst value among the compared applications.
      </p>
      <SecurityContextPanel block={view.security_context} />
    </Frame>
  );
}
