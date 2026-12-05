import * as React from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Database, Filter, Play, Plus, X } from "lucide-react";
import { api } from "@shared/services/api";
import { useEntity } from "@shared/hooks/queries";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Input, NativeSelect, Table, TBody, TD, TH, THead, TR, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@shared/components/ui";
import { DataTable, DomainBadge, EmptyState, ErrorState, Loading, PageHeader, SqlBlock, StatusBadge, TagList } from "@shared/components/common";
import { cn, formatCell } from "@shared/lib/utils";

type ExEntity = { key: string; name: string; domain: string; table: string; records: number; primary_key: string; display_attribute: string | null; is_custom: boolean };
type FilterRow = { attribute: string; op: string; value: string };
const OPS: [string, string][] = [["eq", "="], ["neq", "≠"], ["gt", ">"], ["gte", "≥"], ["lt", "<"], ["lte", "≤"], ["contains", "contains"], ["is_null", "is empty"], ["not_null", "is not empty"]];
const PAGE = 50;

export default function DataExplorerPage() {
  const [params, setParams] = useSearchParams();
  const entityKey = params.get("entity");
  const ents = useQuery({ queryKey: ["explorer-entities"], queryFn: () => api.get<ExEntity[]>("/api/explorer/entities") });
  React.useEffect(() => {
    if (!entityKey && ents.data?.length) setParams({ entity: ents.data[0].key }, { replace: true });
  }, [entityKey, ents.data, setParams]);
  const grouped = (ents.data ?? []).reduce<Record<string, ExEntity[]>>((a, e) => ((a[e.domain] ??= []).push(e), a), {});

  return (
    <div className="flex h-full flex-col">
      <PageHeader icon={<Database className="size-4" />} title="Data Explorer" description="Browse the records behind each ontology entity, follow relationships and preview governed queries." />
      <Tabs defaultValue="records" className="flex min-h-0 flex-1 flex-col">
        <div className="border-b bg-white px-6 pt-2">
          <TabsList>
            <TabsTrigger value="records">Entity records</TabsTrigger>
            <TabsTrigger value="sql">Query preview</TabsTrigger>
            <TabsTrigger value="coverage">Data coverage</TabsTrigger>
          </TabsList>
        </div>
        <TabsContent value="records" className="mt-0 flex min-h-0 flex-1">
          <div className="w-60 shrink-0 overflow-y-auto border-r bg-white py-2">
            {ents.isLoading && <Loading className="px-3" />}
            {Object.entries(grouped).map(([d, list]) => (
              <div key={d} className="mb-2">
                <div className="px-3 py-1"><DomainBadge domain={d} /></div>
                {list.map((e) => (
                  <button key={e.key} onClick={() => setParams({ entity: e.key })} className={cn("flex w-full items-center gap-2 px-3 py-1.5 text-left text-[13px] hover:bg-slate-50", e.key === entityKey && "bg-blue-50 font-medium text-blue-800")}>
                    <span className="min-w-0 flex-1 truncate">{e.name}</span>
                    {e.is_custom && <Badge variant="violet">custom</Badge>}
                    <span className="text-[11px] tabular-nums text-muted-foreground">{e.records.toLocaleString()}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
          <div className="min-w-0 flex-1 overflow-y-auto p-5">{entityKey && <EntityRecords key={entityKey} entityKey={entityKey} />}</div>
        </TabsContent>
        <TabsContent value="sql" className="mt-0 flex-1 overflow-y-auto p-6"><QueryPreview /></TabsContent>
        <TabsContent value="coverage" className="mt-0 flex-1 overflow-y-auto p-6"><Coverage /></TabsContent>
      </Tabs>
    </div>
  );
}

function EntityRecords({ entityKey }: { entityKey: string }) {
  const entity = useEntity(entityKey);
  const [filters, setFilters] = React.useState<FilterRow[]>([]);
  const [applied, setApplied] = React.useState<FilterRow[]>([]);
  const [order, setOrder] = React.useState<{ by: string | null; desc: boolean }>({ by: null, desc: false });
  const [offset, setOffset] = React.useState(0);
  const [record, setRecord] = React.useState<Record<string, any> | null>(null);
  const qs = new URLSearchParams({ filters: JSON.stringify(applied.filter((f) => f.attribute)), limit: String(PAGE), offset: String(offset), desc: String(order.desc), ...(order.by ? { order_by: order.by } : {}) });
  const recs = useQuery({ queryKey: ["records", entityKey, qs.toString()], queryFn: () => api.get<{ columns: string[]; rows: any[]; total: number; sql: string }>(`/api/explorer/entities/${entityKey}/records?${qs}`) });
  const e = entity.data;
  const attrs = e?.attributes ?? [];
  const pk = e?.primary_key ?? "";

  return (
    <div className="space-y-3">
      {e && (
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-[15px] font-semibold text-slate-900">{e.name}</h2>
          <span className="font-mono text-xs text-muted-foreground">{e.source_table}</span>
          <span className="text-xs text-muted-foreground">· {recs.data?.total?.toLocaleString() ?? "…"} records</span>
          <Button size="sm" variant="outline" className="ml-auto" onClick={() => setFilters([...filters, { attribute: attrs[0]?.column_name ?? "", op: "eq", value: "" }])}><Filter /> Add filter</Button>
        </div>
      )}
      {filters.length > 0 && (
        <Card className="space-y-2 p-3">
          {filters.map((f, i) => (
            <div key={i} className="flex items-center gap-2">
              <NativeSelect className="w-56" value={f.attribute} onChange={(ev) => setFilters(filters.map((x, j) => (j === i ? { ...x, attribute: ev.target.value } : x)))}>
                {attrs.map((a) => <option key={a.column_name} value={a.column_name}>{a.column_name}</option>)}
              </NativeSelect>
              <NativeSelect className="w-36" value={f.op} onChange={(ev) => setFilters(filters.map((x, j) => (j === i ? { ...x, op: ev.target.value } : x)))}>
                {OPS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </NativeSelect>
              {!["is_null", "not_null"].includes(f.op) && <Input className="w-60" value={f.value} onChange={(ev) => setFilters(filters.map((x, j) => (j === i ? { ...x, value: ev.target.value } : x)))} />}
              <Button size="icon-sm" variant="ghost" onClick={() => setFilters(filters.filter((_, j) => j !== i))} aria-label="Remove filter"><X /></Button>
            </div>
          ))}
          <div className="flex gap-2">
            <Button size="sm" onClick={() => { setApplied(filters); setOffset(0); }}>Apply</Button>
            <Button size="sm" variant="ghost" onClick={() => { setFilters([]); setApplied([]); setOffset(0); }}>Clear</Button>
          </div>
        </Card>
      )}
      {recs.error && <ErrorState error={recs.error} />}
      {recs.isLoading && <Loading rows={8} />}
      {recs.data && (
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
          <div className="min-w-0 space-y-2">
            <div className="overflow-auto rounded-md border bg-white">
              <Table>
                <THead>
                  <TR>
                    {recs.data.columns.map((c) => (
                      <TH key={c} className="cursor-pointer select-none hover:text-slate-900" onClick={() => setOrder({ by: c, desc: order.by === c ? !order.desc : false })}>
                        {c}{order.by === c ? (order.desc ? " ↓" : " ↑") : ""}
                      </TH>
                    ))}
                  </TR>
                </THead>
                <TBody>
                  {recs.data.rows.map((r, i) => (
                    <TR key={i} className={cn("cursor-pointer", record && record[pk] === r[pk] && "bg-blue-50")} onClick={() => setRecord(r)}>
                      {recs.data!.columns.map((c) => <TD key={c} className="max-w-[240px] truncate tabular-nums">{formatCell(r[c])}</TD>)}
                    </TR>
                  ))}
                </TBody>
              </Table>
            </div>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Button size="icon-sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} aria-label="Previous page"><ChevronLeft /></Button>
              <span>{recs.data.total ? `${offset + 1}–${Math.min(offset + PAGE, recs.data.total)} of ${recs.data.total.toLocaleString()}` : "0 rows"}</span>
              <Button size="icon-sm" variant="outline" disabled={offset + PAGE >= recs.data.total} onClick={() => setOffset(offset + PAGE)} aria-label="Next page"><ChevronRight /></Button>
            </div>
            <SqlBlock sql={recs.data.sql} title="Generated query (parameterised, read-only)" maxHeight={120} />
          </div>
          <div>{record ? <RecordPanel entityKey={entityKey} record={record} pk={pk} onClose={() => setRecord(null)} /> : <EmptyState title="Select a record" description="See its attributes and every related record resolved through the ontology." />}</div>
        </div>
      )}
    </div>
  );
}

function RecordPanel({ entityKey, record, pk, onClose }: { entityKey: string; record: Record<string, any>; pk: string; onClose: () => void }) {
  const id = String(record[pk]);
  const rel = useQuery({ queryKey: ["record-rels", entityKey, id], queryFn: () => api.get<{ relationship: string; name: string; direction: string; other_entity: string; other_entity_name: string; count: number; items: { id: string; name: string }[]; error?: string }[]>(`/api/explorer/entities/${entityKey}/records/${encodeURIComponent(id)}/relationships`) });
  return (
    <Card className="sticky top-0">
      <CardHeader>
        <CardTitle className="font-mono">{id}</CardTitle>
        <Button size="icon-sm" variant="ghost" onClick={onClose} aria-label="Close"><X /></Button>
      </CardHeader>
      <CardContent className="space-y-3">
        <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-xs">
          {Object.entries(record).map(([k, v]) => (
            <React.Fragment key={k}><dt className="text-muted-foreground">{k}</dt><dd className="break-all text-slate-800">{formatCell(v)}</dd></React.Fragment>
          ))}
        </dl>
        <div>
          <div className="mb-1 text-xs font-semibold text-slate-700">Related records</div>
          {rel.isLoading && <Loading rows={2} />}
          <div className="space-y-2">
            {(rel.data ?? []).map((r) => (
              <div key={r.relationship + r.direction} className="rounded-md border p-2 text-xs">
                <div className="flex items-center gap-1.5">
                  <span className="text-slate-400">{r.direction === "outgoing" ? "→" : "←"}</span>
                  <span className="font-semibold text-blue-700">{r.name}</span>
                  <span className="text-slate-600">{r.other_entity_name}</span>
                  <span className="ml-auto tabular-nums text-muted-foreground">{r.count}</span>
                </div>
                {r.error ? <p className="mt-1 text-red-700">{r.error}</p> : <div className="mt-1 flex flex-wrap gap-1">{r.items.slice(0, 12).map((it) => <Badge key={it.id} variant="outline" title={it.id}>{it.name || it.id}</Badge>)}{r.count > 12 && <span className="text-muted-foreground">+{r.count - 12}</span>}</div>}
              </div>
            ))}
            {rel.data?.length === 0 && <p className="text-xs text-muted-foreground">No relationships defined for this entity.</p>}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

function QueryPreview() {
  const [sql, setSql] = React.useState("SELECT a.name, a.criticality, COUNT(*) AS open_vulns\nFROM secdata.applications a\nJOIN secdata.vulnerabilities v ON v.application_id = a.application_id\nWHERE v.remediated_at IS NULL\nGROUP BY a.name, a.criticality\nORDER BY open_vulns DESC");
  const [res, setRes] = React.useState<any>(null);
  const [busy, setBusy] = React.useState(false);
  const allow = useQuery({ queryKey: ["allowlist"], queryFn: () => api.get<Record<string, string[]>>("/api/ontology/allowlist") });
  async function run() {
    setBusy(true);
    try {
      setRes(await api.post("/api/explorer/query", { sql, limit: 200 }));
    } catch (e: any) {
      setRes({ ok: false, errors: [e.message] });
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
      <div className="space-y-3">
        <Textarea rows={10} className="font-mono text-[12px]" value={sql} onChange={(e) => setSql(e.target.value)} />
        <div className="flex items-center gap-3">
          <Button onClick={run} disabled={busy}><Play /> Validate & run</Button>
          <span className="text-xs text-muted-foreground">Single read-only SELECT over allowlisted tables and columns. Results are capped at 200 rows.</span>
        </div>
        {res && !res.ok && <div className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800"><div className="font-medium">Query rejected</div><ul className="list-disc pl-4">{res.errors.map((e: string, i: number) => <li key={i}>{e}</li>)}</ul></div>}
        {res?.ok && (
          <>
            <div className="flex gap-3 text-xs text-muted-foreground"><StatusBadge status="ok" /> {res.row_count} rows{res.truncated ? " (truncated)" : ""} · {res.duration_ms} ms · reads {res.tables?.join(", ")}</div>
            <DataTable columns={res.columns} rows={res.rows} maxRows={200} />
          </>
        )}
      </div>
      <Card className="max-h-[70vh] overflow-y-auto">
        <CardHeader><CardTitle>Allowlisted tables</CardTitle></CardHeader>
        <CardContent className="space-y-2">
          {Object.entries(allow.data ?? {}).map(([t, cols]) => (
            <details key={t} className="text-xs">
              <summary className="cursor-pointer font-mono text-slate-700">{t}</summary>
              <div className="mt-1 pl-3 font-mono text-[11px] text-muted-foreground">{cols.join(", ")}</div>
            </details>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}

function Coverage() {
  const q = useQuery({ queryKey: ["coverage"], queryFn: () => api.get<{ tables: { table: string; kind: string; domain: string | null; description: string; entity: string | null; capabilities: string[] }[]; unregistered?: string[] }>("/api/explorer/coverage") });
  if (q.isLoading) return <Loading rows={6} />;
  if (q.error) return <ErrorState error={q.error} />;
  return (
    <div className="space-y-4">
      <Card className="overflow-hidden">
        <Table>
          <THead><TR><TH>Table</TH><TH>Kind</TH><TH>Domain</TH><TH>Entity</TH><TH>Used by capabilities</TH><TH>Description</TH></TR></THead>
          <TBody>
            {(q.data?.tables ?? []).map((t) => (
              <TR key={t.table}>
                <TD className="font-mono text-xs">{t.table}</TD>
                <TD><Badge variant={t.kind === "entity" ? "blue" : t.kind === "link" ? "secondary" : "outline"}>{t.kind}</Badge></TD>
                <TD>{t.domain ? <DomainBadge domain={t.domain} /> : "—"}</TD>
                <TD className="text-xs">{t.entity ?? "—"}</TD>
                <TD><TagList items={t.capabilities} /></TD>
                <TD className="max-w-[320px] truncate text-xs text-slate-600">{t.description}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
      </Card>
      {q.data?.unregistered?.length ? (
        <Card>
          <CardHeader><CardTitle>Tables not yet in the ontology</CardTitle></CardHeader>
          <CardContent><p className="mb-2 text-xs text-muted-foreground">These tables exist in the analytics schema but are not mapped to an entity, so the agent cannot query them. Create an entity on the Ontology page to onboard one.</p><TagList items={q.data.unregistered} variant="outline" /></CardContent>
        </Card>
      ) : null}
    </div>
  );
}
