import * as React from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, BarChart3 } from "lucide-react";
import { usePromptAnalytics } from "@shared/hooks/prompts";
import { Card, CardContent, CardHeader, CardTitle, Field, Input, NativeSelect, Table, TBody, TD, TH, THead, TR } from "@shared/components/ui";
import { EmptyState, ErrorState, Loading, PageBody, PageHeader, StatCard, StatusBadge } from "@shared/components/common";
import { BarSeriesChart, ChartFrame, LineSeriesChart } from "@shared/components/charts";
import { usePromptDomains } from "@shared/hooks/prompts";

const pct = (v?: number | null) => (v == null ? "—" : `${Math.round(v * 100)}%`);
const iso = (d: Date) => d.toISOString().slice(0, 10);

export default function PromptAnalyticsPage() {
  const today = new Date();
  const [from, setFrom] = React.useState(iso(new Date(today.getTime() - 29 * 86400_000)));
  const [to, setTo] = React.useState(iso(today));
  const [domain, setDomain] = React.useState("");
  const a = usePromptAnalytics({ from, to, domain: domain || undefined });
  const domains = usePromptDomains();
  const data = a.data;
  return (
    <>
      <PageHeader
        icon={<BarChart3 className="size-4" />}
        title="Prompt usage analytics"
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/admin/prompts" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Prompt Management</Link>
            <span>Which prompts analysts run, how often they complete, and which go unused. Bookmarks show interest, not analytical quality.</span>
          </span>
        }
      />
      <PageBody>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="From"><Input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></Field>
          <Field label="To"><Input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} /></Field>
          <Field label="Domain">
            <NativeSelect className="w-56" value={domain} onChange={(e) => setDomain(e.target.value)}>
              <option value="">All domains</option>
              {(domains.data ?? []).map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
            </NativeSelect>
          </Field>
          {data?.scope === "owned" && <span className="pb-2 text-xs text-muted-foreground">Showing prompts you own.</span>}
        </div>
        {a.isLoading ? <Loading rows={6} /> : a.error ? <ErrorState error={a.error} retry={a.refetch} /> : data && (
          <>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <StatCard label="Executions" value={data.totals.executions} />
              <StatCard label="Unique users" value={data.totals.unique_users} />
              <StatCard label="Prompts used" value={`${data.totals.prompts_used} / ${data.totals.published}`} sub="of published" />
              <StatCard label="Completed" value={pct(data.totals.success_rate)} sub="of finished runs" tone={data.totals.success_rate != null && data.totals.success_rate < 0.8 ? "amber" : "green"} />
              <StatCard label="Bookmarks" value={data.totals.favorites} sub="all time" />
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <ChartFrame title="Executions over time" subtitle={`${data.range.from} to ${data.range.to}`}>
                <LineSeriesChart data={data.over_time} series={[{ key: "executions", label: "Executions" }]} area height={220} />
              </ChartFrame>
              <ChartFrame title="Executions by domain">
                {data.by_domain.length ? <BarSeriesChart data={data.by_domain} x="label" series={[{ key: "executions", label: "Executions" }]} horizontal height={220} /> : <EmptyState title="No executions in this range" />}
              </ChartFrame>
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader><CardTitle>Most used prompts</CardTitle></CardHeader>
                <CardContent>
                  {!data.top_prompts.length ? <p className="text-xs text-muted-foreground">No prompt was executed in this range.</p> : (
                    <Table>
                      <THead><TR><TH>Prompt</TH><TH className="text-right">Uses</TH><TH className="text-right">Users</TH><TH className="text-right">Completed</TH><TH className="text-right">Bookmarks</TH></TR></THead>
                      <TBody>
                        {data.top_prompts.map((r: any) => (
                          <TR key={r.id}>
                            <TD><Link className="text-blue-700 hover:underline" to={`/admin/prompts/${r.id}`}>{r.title}</Link><div className="text-[11px] text-slate-400">{r.domain_label}</div></TD>
                            <TD className="text-right tabular-nums">{r.uses}</TD>
                            <TD className="text-right tabular-nums">{r.unique_users}</TD>
                            <TD className="text-right tabular-nums">{pct(r.success_rate)}{r.failures ? <span className="ml-1 text-[11px] text-red-600">({r.failures} failed)</span> : null}</TD>
                            <TD className="text-right tabular-nums">{r.favorites}</TD>
                          </TR>
                        ))}
                      </TBody>
                    </Table>
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle>Low or no usage</CardTitle></CardHeader>
                <CardContent>
                  <p className="mb-2 text-xs text-muted-foreground">Published prompts used at most once in this range: candidates to reword, re-categorise or retire.</p>
                  <Table>
                    <THead><TR><TH>Prompt</TH><TH>Status</TH><TH className="text-right">Uses</TH><TH className="text-right">Bookmarks</TH></TR></THead>
                    <TBody>
                      {data.low_usage.map((r: any) => (
                        <TR key={r.id}>
                          <TD><Link className="text-blue-700 hover:underline" to={`/admin/prompts/${r.id}`}>{r.title}</Link><div className="text-[11px] text-slate-400">{r.domain_label}{r.is_featured && " · featured"}</div></TD>
                          <TD><StatusBadge status={r.status} /></TD>
                          <TD className="text-right tabular-nums">{r.uses}</TD>
                          <TD className="text-right tabular-nums">{r.favorites}</TD>
                        </TR>
                      ))}
                    </TBody>
                  </Table>
                </CardContent>
              </Card>
            </div>
          </>
        )}
      </PageBody>
    </>
  );
}
