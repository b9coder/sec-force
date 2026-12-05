import * as React from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Bug, Building2, CalendarClock, LayoutDashboard, Radar, ShieldAlert, Siren, TrendingUp } from "lucide-react";
import { api } from "@shared/services/api";
import { useDomains } from "@shared/hooks/queries";
import { Button, Card, CardContent, CardHeader, CardTitle, NativeSelect } from "@shared/components/ui";
import { ClassificationBadge, ConfidenceMeter, DataTable, DomainBadge, EmptyState, ErrorState, Loading, PageBody, PageHeader, SeverityBadge, StatCard, StatusBadge } from "@shared/components/common";
import { BarSeriesChart, ChartFrame, LineSeriesChart } from "@shared/components/charts";
import { formatValue, SEVERITY_COLORS, timeAgo } from "@shared/lib/utils";

interface Dashboard {
  as_of: string;
  kpis: Record<string, number>;
  signals: Record<string, number>;
  top_signals: { id: string; title: string; domain: string; severity: string; confidence: number; classification: string; priority: number; trend_direction: string | null; investigation_id: string; capability_id: string | null; created_at: string }[];
  worsening_trends: { id: string; title: string; domain: string; severity: string; change: number | null; label: string | null }[];
  risk_by_domain: { domain: string; key: string; critical: number; high: number; medium: number; low: number }[];
  charts: Record<string, any>;
  recent_investigations: { id: string; mode: string; question: string; status: string; domains: string[]; started_at: string; duration_ms: number | null }[];
  jobs: { id: number; name: string; enabled: boolean; frequency: string; last_status: string | null; next_run_at: string | null; last_run_at: string | null }[];
  recent_runs: { id: number; job_id: number; job_name: string; status: string; signals_found: number; started_at: string }[];
}

const SEV_SERIES = (["critical", "high", "medium", "low"] as const).map((k) => ({ key: k, label: k[0].toUpperCase() + k.slice(1), color: SEVERITY_COLORS[k] }));

function ChartOrError({ data, children }: { data: any; children: React.ReactNode }) {
  if (!data) return null;
  if (!Array.isArray(data)) return <p className="py-8 text-center text-xs text-red-700">Chart unavailable: {data.error}</p>;
  if (!data.length) return <p className="py-8 text-center text-xs text-muted-foreground">No data in range</p>;
  return <>{children}</>;
}

export default function DashboardPage() {
  const [domain, setDomain] = React.useState("all");
  const domains = useDomains();
  const nav = useNavigate();
  const q = useQuery({ queryKey: ["dashboard", domain], queryFn: () => api.get<Dashboard>(`/api/dashboard?domain=${domain}`), refetchInterval: 60_000 });
  const d = q.data;
  const show = (k: string) => domain === "all" || domain === k;

  return (
    <>
      <PageHeader
        icon={<LayoutDashboard className="size-4" />}
        title="Security Intelligence"
        description={d ? `Current signal state and posture metrics computed from the data, as of ${d.as_of}.` : "Current signal state and posture metrics."}
        actions={
          <>
            <NativeSelect value={domain} onChange={(e) => setDomain(e.target.value)} className="w-56" aria-label="Domain filter">
              <option value="all">All domains</option>
              {(domains.data ?? []).map((x) => (
                <option key={x.key} value={x.key}>
                  {x.name}
                </option>
              ))}
            </NativeSelect>
            <Button variant="secondary" onClick={() => nav("/chat")}>
              <Radar /> Investigate in chat
            </Button>
          </>
        }
      />
      <PageBody>
        {q.isLoading && <Loading rows={6} />}
        {q.error && <ErrorState error={q.error} retry={q.refetch} />}
        {d && (
          <>
            <div className="grid gap-3 sm:grid-cols-3 xl:grid-cols-6">
              <StatCard label="Active signals" value={d.signals.total ?? 0} sub={`${d.signals.confirmed ?? 0} confirmed · ${d.signals.hypotheses ?? 0} hypotheses`} icon={<ShieldAlert className="size-4" />} />
              <StatCard label="Critical signals" value={d.signals.critical ?? 0} tone={(d.signals.critical ?? 0) > 0 ? "red" : "green"} sub={`${d.signals.high ?? 0} high`} icon={<AlertTriangle className="size-4" />} />
              <StatCard label="Worsening trends" value={d.signals.worsening ?? 0} tone={(d.signals.worsening ?? 0) > 0 ? "amber" : "green"} sub="vs baseline" icon={<TrendingUp className="size-4" />} />
              {show("vulnerability") && <StatCard label="Open vulnerabilities" value={formatValue(d.kpis.open_vulns, "int")} sub={`${formatValue(d.kpis.overdue_vulns, "int")} past SLA`} icon={<Bug className="size-4" />} />}
              {show("soc") && <StatCard label="Incidents (30 days)" value={formatValue(d.kpis.incidents_30d, "int")} sub={`${formatValue(d.kpis.open_incidents, "int")} still open`} icon={<Siren className="size-4" />} />}
              {show("third_party") && <StatCard label="High-risk vendors" value={formatValue(d.kpis.high_risk_vendors, "int")} sub={`${formatValue(d.kpis.open_critical_vendor_findings, "int")} open critical findings`} icon={<Building2 className="size-4" />} />}
            </div>

            <div className="grid gap-4 xl:grid-cols-3">
              <Card className="xl:col-span-2">
                <CardHeader>
                  <CardTitle>Top security signals</CardTitle>
                  <Link className="text-xs text-blue-700 hover:underline" to="/investigations">
                    All investigations →
                  </Link>
                </CardHeader>
                <CardContent className="space-y-1.5">
                  {d.top_signals.length === 0 && (
                    <EmptyState title="No signals yet" description="Run an investigation, autonomous discovery or a scheduled job to populate signals." action={<Button onClick={() => nav("/chat")}>Open chat</Button>} />
                  )}
                  {d.top_signals.map((s) => (
                    <Link key={s.id} to={`/investigations/${s.investigation_id}`} className="flex items-center gap-3 rounded-md border px-3 py-2 hover:bg-slate-50">
                      <SeverityBadge severity={s.severity} />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-[13px] font-medium text-slate-800">{s.title}</div>
                        <div className="mt-0.5 flex items-center gap-2 text-[11px] text-muted-foreground">
                          <DomainBadge domain={s.domain} />
                          <ClassificationBadge value={s.classification} />
                          {s.capability_id && <span>{s.capability_id}</span>}
                          <span>{timeAgo(s.created_at)}</span>
                        </div>
                      </div>
                      <ConfidenceMeter value={s.confidence} compact />
                      <span className="w-10 text-right text-xs tabular-nums text-slate-500">P{Math.round(s.priority)}</span>
                    </Link>
                  ))}
                </CardContent>
              </Card>
              <div className="space-y-4">
                <ChartFrame title="Signals by domain and severity" subtitle="Latest state per capability, last 30 days">
                  {d.risk_by_domain.length ? <BarSeriesChart data={d.risk_by_domain} x="domain" series={SEV_SERIES} stacked horizontal height={170} /> : null}
                </ChartFrame>
                <Card>
                  <CardHeader>
                    <CardTitle>Worsening trends</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2">
                    {d.worsening_trends.length === 0 && <p className="text-xs text-muted-foreground">No deteriorating trends detected.</p>}
                    {d.worsening_trends.map((t) => (
                      <div key={t.id} className="flex items-start gap-2 text-xs">
                        <TrendingUp className="mt-0.5 size-3.5 shrink-0 text-red-600" />
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-slate-800">{t.label ?? t.title}</div>
                          <div className="truncate text-[11px] text-muted-foreground">{t.title}</div>
                        </div>
                        <span className="font-medium tabular-nums text-red-700">{t.change !== null ? formatValue(t.change, "pct_change") : "—"}</span>
                      </div>
                    ))}
                  </CardContent>
                </Card>
              </div>
            </div>

            {show("vulnerability") && (
              <div className="grid gap-4 lg:grid-cols-3">
                <ChartFrame title="Vulnerability backlog" subtitle="Open vulnerabilities at each fortnight">
                  <ChartOrError data={d.charts.vuln_backlog}>
                    <LineSeriesChart data={d.charts.vuln_backlog} series={[{ key: "open_total", label: "Open" }, { key: "open_critical_high", label: "Critical + high" }, { key: "overdue", label: "Past SLA" }]} />
                  </ChartOrError>
                </ChartFrame>
                <ChartFrame title="Monthly remediation rate" subtitle="Remediated ÷ detected per month">
                  <ChartOrError data={d.charts.remediation_rate}>
                    <LineSeriesChart data={d.charts.remediation_rate} series={[{ key: "rate", label: "Remediation rate" }]} format="pct" />
                  </ChartOrError>
                </ChartFrame>
                <ChartFrame title="Applications with most open critical/high" subtitle="Top 10">
                  <ChartOrError data={d.charts.top_apps}>
                    <BarSeriesChart data={d.charts.top_apps} x="name" series={[{ key: "open_critical_high", label: "Open critical/high" }]} horizontal height={240} />
                  </ChartOrError>
                </ChartFrame>
              </div>
            )}

            {show("soc") && (
              <div className="grid gap-4 lg:grid-cols-3">
                <div className="lg:col-span-2">
                  <ChartFrame title="Weekly incident volume by severity">
                    <ChartOrError data={d.charts.incident_volume}>
                      <BarSeriesChart data={d.charts.incident_volume} x="period" series={SEV_SERIES} stacked />
                    </ChartOrError>
                  </ChartFrame>
                </div>
                <ChartFrame title="Incidents by severity" subtitle="Lookback window">
                  <ChartOrError data={d.charts.incident_severity}>
                    <BarSeriesChart data={d.charts.incident_severity} x="severity" series={[{ key: "incidents", label: "Incidents" }]} />
                  </ChartOrError>
                </ChartFrame>
              </div>
            )}

            {show("third_party") && (
              <div className="grid gap-4 lg:grid-cols-2">
                <ChartFrame title="Average vendor risk score" subtitle="All vendors vs critical-tier vendors, monthly">
                  <ChartOrError data={d.charts.vendor_risk}>
                    <LineSeriesChart data={d.charts.vendor_risk} series={[{ key: "all_vendors", label: "All vendors" }, { key: "critical_vendors", label: "Critical vendors" }]} />
                  </ChartOrError>
                </ChartFrame>
                <ChartFrame title="Highest-risk vendors">
                  <ChartOrError data={d.charts.top_vendors}>
                    <DataTable
                      columns={["name", "criticality", "current_risk_score", "risk_rating", "open_findings"]}
                      rows={d.charts.top_vendors}
                      maxRows={8}
                      render={(c, v) => (c === "risk_rating" ? <SeverityBadge severity={v} /> : c === "current_risk_score" ? formatValue(v) : String(v ?? "—"))}
                    />
                  </ChartOrError>
                </ChartFrame>
              </div>
            )}

            <div className="grid gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle>Recent investigations</CardTitle>
                </CardHeader>
                <CardContent className="space-y-1">
                  {d.recent_investigations.map((r) => (
                    <Link key={r.id} to={`/investigations/${r.id}`} className="flex items-center gap-2 rounded px-2 py-1.5 text-xs hover:bg-slate-50">
                      <StatusBadge status={r.status} />
                      <span className="w-20 shrink-0 text-muted-foreground">{r.mode}</span>
                      <span className="min-w-0 flex-1 truncate text-slate-800">{r.question}</span>
                      <span className="shrink-0 text-muted-foreground">{timeAgo(r.started_at)}</span>
                    </Link>
                  ))}
                  {!d.recent_investigations.length && <p className="text-xs text-muted-foreground">None yet.</p>}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle>Scheduled intelligence</CardTitle>
                  <Link className="text-xs text-blue-700 hover:underline" to="/jobs">
                    Manage jobs →
                  </Link>
                </CardHeader>
                <CardContent className="space-y-1">
                  {d.jobs.map((j) => (
                    <Link key={j.id} to={`/jobs/${j.id}`} className="flex items-center gap-2 rounded px-2 py-1.5 text-xs hover:bg-slate-50">
                      <CalendarClock className="size-3.5 text-slate-400" />
                      <span className="min-w-0 flex-1 truncate text-slate-800">{j.name}</span>
                      <StatusBadge status={j.enabled ? j.last_status ?? "pending" : "inactive"} />
                      <span className="w-24 shrink-0 text-right text-muted-foreground">{j.next_run_at ? `next ${timeAgo(j.next_run_at)}` : "—"}</span>
                    </Link>
                  ))}
                  {!d.jobs.length && <p className="text-xs text-muted-foreground">No scheduled jobs.</p>}
                </CardContent>
              </Card>
            </div>
          </>
        )}
      </PageBody>
    </>
  );
}
