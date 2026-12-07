import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, CloudDownload, ExternalLink, History, Loader2, RefreshCw, Save, ScrollText, XCircle } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, Section, Switch, Table, TBody, TD, TH, THead, TR, Tip } from "@shared/components/ui";
import { ErrorState, KeyValue, Loading, PageBody, PageHeader } from "@shared/components/common";

export interface SyncRun {
  id: number;
  source_key: string;
  trigger: "scheduled" | "manual" | "bootstrap" | "snapshot" | string;
  mode: "incremental" | "full" | "snapshot" | string;
  status: "queued" | "running" | "succeeded" | "failed" | "skipped" | string;
  triggered_by: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  retrieved: number;
  inserted: number;
  updated: number;
  unchanged: number;
  removed: number;
  attempts: number;
  source_version: string | null;
  published_at: string | null;
  error: string | null;
  logs: { at: string; message: string }[];
}

export interface ExternalSource {
  key: string;
  name: string;
  description: string;
  provider: string;
  url: string;
  homepage: string;
  data_elements: string[];
  enabled: boolean;
  interval_hours: number;
  run_at: string | null;
  stale_after_hours: number;
  full_sync_every_days: number;
  status: "active" | "syncing" | "failed" | "disabled";
  running: boolean;
  stale: boolean;
  last_success_at: string | null;
  last_attempt_at: string | null;
  last_full_sync_at: string | null;
  next_run_at: string | null;
  last_counts: { retrieved?: number; inserted?: number; updated?: number; unchanged?: number; removed?: number };
  last_error: string | null;
  source_version: string | null;
  published_at: string | null;
  records: number;
  updated_by: string;
  last_run: SyncRun | null;
}

interface AuditEntry { id: number; at: string; actor: string; role: string; action: string; key: string; details: Record<string, any> }

const BASE = "/api/admin/external-sources";

function relative(iso: string | null): string {
  if (!iso) return "";
  const diff = new Date(iso).getTime() - Date.now();
  const m = Math.round(Math.abs(diff) / 60000);
  const span = m < 1 ? "less than a minute" : m < 90 ? `${m} min` : m < 48 * 60 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} days`;
  return diff > 0 ? `in ${span}` : `${span} ago`;
}

function When({ iso, empty = "Never" }: { iso: string | null; empty?: string }) {
  if (!iso) return <span className="text-slate-400">{empty}</span>;
  return (
    <span>
      {new Date(iso).toLocaleString()} <span className="text-slate-400">({relative(iso)})</span>
    </span>
  );
}

const duration = (ms: number | null) => (ms === null ? "—" : ms < 1000 ? `${ms} ms` : ms < 60000 ? `${(ms / 1000).toFixed(1)} s` : `${(ms / 60000).toFixed(1)} min`);

export function StatusBadge({ s }: { s: Pick<ExternalSource, "status" | "running" | "stale" | "enabled"> }) {
  const status = s.running ? "syncing" : s.status;
  return (
    <span className="flex items-center gap-1.5" data-testid="source-status">
      {status === "syncing" && <Badge variant="blue"><Loader2 className="size-3 animate-spin" /> Syncing</Badge>}
      {status === "active" && <Badge variant="green"><CheckCircle2 className="size-3" /> Active</Badge>}
      {status === "failed" && <Badge variant="red"><XCircle className="size-3" /> Failed</Badge>}
      {status === "disabled" && <Badge variant="outline">Disabled</Badge>}
      {s.stale && s.enabled && (
        <Tip content="The last successful sync is older than the freshness threshold. Agents disclose this limitation in their analysis.">
          <Badge variant="amber"><AlertTriangle className="size-3" /> Stale</Badge>
        </Tip>
      )}
    </span>
  );
}

const RUN_BADGE: Record<string, React.ComponentProps<typeof Badge>["variant"]> = { succeeded: "green", failed: "red", running: "blue", queued: "secondary", skipped: "outline" };

function Counts({ c }: { c: Partial<Pick<SyncRun, "retrieved" | "inserted" | "updated" | "unchanged" | "removed">> }) {
  return (
    <span className="tabular-nums" data-testid="source-counts">
      {c.retrieved ?? 0} retrieved · {c.inserted ?? 0} inserted · {c.updated ?? 0} updated · {c.unchanged ?? 0} unchanged
      {c.removed ? ` · ${c.removed} removed` : ""}
    </span>
  );
}

function ScheduleForm({ s }: { s: ExternalSource }) {
  const initial = { interval_hours: s.interval_hours, run_at: s.run_at ?? "00:00", stale_after_hours: s.stale_after_hours, full_sync_every_days: s.full_sync_every_days };
  const [v, setV] = React.useState(initial);
  React.useEffect(() => setV(initial), [JSON.stringify(initial)]);
  const dirty = JSON.stringify(v) !== JSON.stringify(initial);
  const save = useApiMutation(() => api.patch(`${BASE}/${s.key}`, v), { invalidate: [["external-sources"], ["external-source-audit"]], success: `${s.name}: schedule saved` });
  const num = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLInputElement>) => setV({ ...v, [k]: Number(e.target.value) });
  return (
    <div className="space-y-2" data-testid={`schedule-${s.key}`}>
      <div className="grid gap-3 sm:grid-cols-4">
        <Field label="Sync every (hours)" info="How often the scheduled sync runs, from 1 to 168 hours.">
          <Input type="number" min={1} max={168} value={v.interval_hours} onChange={num("interval_hours")} aria-label="Sync every (hours)" />
        </Field>
        <Field label="Starting at (UTC)" info="The time of day the schedule is anchored to, in UTC.">
          <Input type="time" value={v.run_at} onChange={(e) => setV({ ...v, run_at: e.target.value })} aria-label="Starting at (UTC)" />
        </Field>
        <Field label="Stale after (hours)" info="When the last successful sync is older than this, agents disclose that the data may be out of date.">
          <Input type="number" min={1} max={720} value={v.stale_after_hours} onChange={num("stale_after_hours")} aria-label="Stale after (hours)" />
        </Field>
        <Field label="Full reconciliation every (days)" info="Incremental syncs read what changed; a periodic full sync re-reads the whole dataset to correct drift.">
          <Input type="number" min={1} max={90} value={v.full_sync_every_days} onChange={num("full_sync_every_days")} aria-label="Full reconciliation every (days)" />
        </Field>
      </div>
      <div className="flex justify-end">
        <Button size="sm" variant="outline" disabled={!dirty || save.isPending} onClick={() => save.mutate(undefined)}><Save /> Save schedule</Button>
      </div>
    </div>
  );
}

function RunHistory({ s }: { s: ExternalSource }) {
  const runs = useQuery({
    queryKey: ["external-source-runs", s.key],
    queryFn: () => api.get<SyncRun[]>(`${BASE}/${s.key}/runs?limit=25`),
    refetchInterval: s.running ? 1500 : false,
  });
  if (runs.isLoading) return <Loading rows={2} />;
  if (runs.error) return <ErrorState error={runs.error} retry={() => runs.refetch()} />;
  const rows = runs.data ?? [];
  if (!rows.length) return <p className="text-[12.5px] text-slate-500">No synchronizations yet.</p>;
  return (
    <Table data-testid={`runs-${s.key}`}>
      <THead>
        <TR><TH>Started</TH><TH>Trigger</TH><TH>Mode</TH><TH>Status</TH><TH>Duration</TH><TH className="text-right">Retrieved</TH><TH className="text-right">Inserted</TH>
          <TH className="text-right">Updated</TH><TH className="text-right">Unchanged</TH><TH className="text-right">Attempts</TH><TH>Version</TH><TH>Error</TH></TR>
      </THead>
      <TBody>
        {rows.map((r) => (
          <TR key={r.id}>
            <TD className="whitespace-nowrap">{r.started_at ? new Date(r.started_at).toLocaleString() : "—"}</TD>
            <TD className="capitalize">{r.trigger}{r.trigger === "manual" ? <span className="text-slate-400"> · {r.triggered_by}</span> : null}</TD>
            <TD className="capitalize">{r.mode}</TD>
            <TD><Badge variant={RUN_BADGE[r.status] ?? "secondary"} className="capitalize">{r.status}</Badge></TD>
            <TD className="tabular-nums">{duration(r.duration_ms)}</TD>
            <TD className="text-right tabular-nums">{r.retrieved}</TD>
            <TD className="text-right tabular-nums">{r.inserted}</TD>
            <TD className="text-right tabular-nums">{r.updated}</TD>
            <TD className="text-right tabular-nums">{r.unchanged}</TD>
            <TD className="text-right tabular-nums">
              <Tip content={r.attempts > 1 ? "HTTP requests, including retries after rate limits or server errors" : "HTTP requests"}><span>{r.attempts}</span></Tip>
            </TD>
            <TD className="font-mono text-[11.5px]">{r.source_version ?? "—"}</TD>
            <TD className="max-w-[22rem] text-[12px] text-red-700">{r.error}</TD>
          </TR>
        ))}
      </TBody>
    </Table>
  );
}

function SourceCard({ s }: { s: ExternalSource }) {
  const refresh = useApiMutation(() => api.post<{ run_id: number }>(`${BASE}/${s.key}/refresh`), {
    invalidate: [["external-sources"], ["external-source-runs", s.key], ["external-source-audit"]],
    success: `${s.name}: sync started`,
  });
  const toggle = useApiMutation((enabled: boolean) => api.patch(`${BASE}/${s.key}`, { enabled }), {
    invalidate: [["external-sources"], ["external-source-audit"]],
    success: (r: any) => `${s.name} ${r.enabled ? "enabled" : "disabled"}`,
  });
  const run = s.last_run;
  const live = s.running && run?.status === "running";
  return (
    <Card data-testid={`source-${s.key}`}>
      <CardHeader>
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle>{s.name}</CardTitle>
            <StatusBadge s={s} />
          </div>
          <CardDescription>{s.description}</CardDescription>
        </div>
        <div className="flex shrink-0 items-center gap-3">
          <label className="flex items-center gap-2 text-[12.5px] text-slate-700">
            <Switch checked={s.enabled} disabled={toggle.isPending || s.running} onCheckedChange={(x) => toggle.mutate(x)} aria-label={`Enable ${s.name}`} />
            {s.enabled ? "Enabled" : "Disabled"}
          </label>
          <Tip content={!s.enabled ? "Enable the source to refresh it" : s.running ? "A sync is in progress" : "Run a sync now, through the same workflow as the schedule"}>
            <span>
              <Button size="sm" disabled={!s.enabled || s.running || refresh.isPending} onClick={() => refresh.mutate(undefined)} data-testid={`refresh-${s.key}`}>
                {s.running || refresh.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} {s.running ? "Syncing…" : "Refresh now"}
              </Button>
            </span>
          </Tip>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {live && (
          <div data-testid={`progress-${s.key}`} className="rounded-md border border-blue-200 bg-blue-50/60 px-3 py-2 text-[12.5px] text-blue-950">
            <div className="flex items-center gap-1.5 font-medium"><Loader2 className="size-3.5 animate-spin" /> {run!.trigger === "manual" ? "Manual" : "Scheduled"} {run!.mode} sync in progress</div>
            <ul className="mt-1 space-y-0.5 text-[12px]">
              {run!.logs.slice(-4).map((l, i) => <li key={i}><span className="text-blue-900/60">{new Date(l.at).toLocaleTimeString()}</span> {l.message}</li>)}
            </ul>
          </div>
        )}
        {!live && s.status === "failed" && s.last_error && (
          <div data-testid={`error-${s.key}`} className="flex gap-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-[12.5px] text-red-900">
            <XCircle className="mt-0.5 size-3.5 shrink-0" />
            <div>
              <span className="font-medium">Most recent sync failed: </span>{s.last_error}
              <div className="text-[11.5px] text-red-900/70">The last successfully ingested data is unchanged and still used, with its date disclosed.</div>
            </div>
          </div>
        )}
        <div className="grid gap-4 lg:grid-cols-2">
          <KeyValue
            items={[
              ["Provider", s.provider],
              ["Endpoint", <a key="u" href={s.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 break-all text-blue-700 hover:underline">{s.url} <ExternalLink className="size-3 shrink-0" /></a>],
              ["Documentation", <a key="h" href={s.homepage} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-blue-700 hover:underline">{s.homepage} <ExternalLink className="size-3 shrink-0" /></a>],
              ["Sync frequency", `Every ${s.interval_hours} h from ${s.run_at ?? "00:00"} UTC; full reconciliation every ${s.full_sync_every_days} day${s.full_sync_every_days === 1 ? "" : "s"}`],
              ["Records stored", <span key="r" className="tabular-nums">{s.records.toLocaleString()}</span>],
              ["Source version", s.source_version ? `${s.source_version}${s.published_at ? `, published ${new Date(s.published_at).toLocaleString()}` : ""}` : "—"],
            ]}
          />
          <KeyValue
            items={[
              ["Last successful sync", <When key="s" iso={s.last_success_at} />],
              ["Last attempted sync", <When key="a" iso={s.last_attempt_at} />],
              ["Next scheduled sync", s.enabled ? <When key="n" iso={s.next_run_at} empty="Not scheduled" /> : <span key="n" className="text-slate-400">Disabled</span>],
              ["Last full reconciliation", <When key="f" iso={s.last_full_sync_at} />],
              ["Last sync result", run ? <span key="l"><Badge variant={RUN_BADGE[run.status] ?? "secondary"} className="mr-1.5 capitalize">{run.status}</Badge><Counts c={run} /></span> : "—"],
              ["Most recent error", s.last_error ? <span key="e" className="text-red-700">{s.last_error}</span> : <span key="e" className="text-slate-400">None</span>],
            ]}
          />
        </div>
        <div>
          <div className="mb-1 text-[12px] font-medium text-slate-600">Data elements</div>
          <div className="flex flex-wrap gap-1.5">{s.data_elements.map((d) => <Badge key={d} variant="outline">{d}</Badge>)}</div>
        </div>
        <ScheduleForm s={s} />
        <Section title="Sync history" icon={<History className="size-4" />}>
          <RunHistory s={s} />
        </Section>
      </CardContent>
    </Card>
  );
}

const ACTIONS: Record<string, string> = { update_config: "Configuration changed", manual_refresh: "Manual refresh" };

function describeAudit(a: AuditEntry): string {
  if (a.action === "manual_refresh") return `Run #${a.details.run_id}${a.details.mode === "full" ? " (full)" : ""}`;
  const changes = a.details.changes as Record<string, { from: unknown; to: unknown }> | undefined;
  if (!changes) return "";
  return Object.entries(changes).map(([k, c]) => `${k.replace(/_/g, " ")}: ${String(c.from)} → ${String(c.to)}`).join("; ");
}

function AuditTrail({ names }: { names: Record<string, string> }) {
  const audit = useQuery({ queryKey: ["external-source-audit"], queryFn: () => api.get<AuditEntry[]>(`${BASE}/audit?limit=50`) });
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-1.5"><ScrollText className="size-4" /> Audit trail</CardTitle>
          <CardDescription>Configuration changes and manual refreshes, with who made them.</CardDescription>
        </div>
      </CardHeader>
      <CardContent>
        {audit.isLoading ? <Loading rows={2} /> : audit.error ? <ErrorState error={audit.error} /> : !(audit.data ?? []).length ? (
          <p className="text-[12.5px] text-slate-500">No configuration changes or manual refreshes yet.</p>
        ) : (
          <Table data-testid="source-audit">
            <THead><TR><TH>When</TH><TH>Who</TH><TH>Source</TH><TH>Action</TH><TH>Details</TH></TR></THead>
            <TBody>
              {audit.data!.map((a) => (
                <TR key={a.id}>
                  <TD className="whitespace-nowrap">{new Date(a.at).toLocaleString()}</TD>
                  <TD>{a.actor} <span className="text-slate-400">({a.role})</span></TD>
                  <TD>{names[a.key] ?? a.key}</TD>
                  <TD>{ACTIONS[a.action] ?? a.action}</TD>
                  <TD className="text-[12px]">{describeAudit(a)}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

export default function ExternalSourcesPage() {
  const sources = useQuery({
    queryKey: ["external-sources"],
    queryFn: () => api.get<ExternalSource[]>(BASE),
    refetchInterval: (q) => ((q.state.data as ExternalSource[] | undefined)?.some((s) => s.running) ? 1500 : 30000),
  });
  const names = Object.fromEntries((sources.data ?? []).map((s) => [s.key, s.name]));
  return (
    <>
      <PageHeader
        icon={<CloudDownload className="size-5" />}
        title="External Data Sources"
        description="Threat intelligence feeds ingested on a schedule into governed tables. Agents read only these local tables, never the feeds directly, and disclose when a source is stale or unavailable."
      />
      <PageBody>
        {sources.isLoading ? <Loading rows={6} /> : sources.error ? <ErrorState error={sources.error} retry={() => sources.refetch()} /> : (
          <>
            {(sources.data ?? []).map((s) => <SourceCard key={s.key} s={s} />)}
            <AuditTrail names={names} />
          </>
        )}
      </PageBody>
    </>
  );
}
