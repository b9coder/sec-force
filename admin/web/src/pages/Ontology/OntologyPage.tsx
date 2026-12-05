import * as React from "react";
import { Link } from "react-router-dom";
import { GitBranch, Network, Pencil, Play, Plus, Power, Table2, Trash2, Waypoints, X } from "lucide-react";
import { toast } from "sonner";
import { api } from "@shared/services/api";
import { useApiMutation, useDomains, useEntities, useEntity, useGraph, useRelationships } from "@shared/hooks/queries";
import type { Relationship } from "@shared/types";
import { Badge, Button, Card, Input, NativeSelect, Table, TBody, TD, TH, THead, TR, Tabs, TabsContent, TabsList, TabsTrigger } from "@shared/components/ui";
import { DataTable, DomainBadge, ErrorState, KeyValue, Loading, PageHeader, SqlBlock, StatusBadge, TagList } from "@shared/components/common";
import { OntologyGraph } from "./OntologyGraph";
import { EntityEditor } from "./EntityEditor";
import { RelationshipEditor } from "./RelationshipEditor";

export default function OntologyPage() {
  const [domain, setDomain] = React.useState("all");
  const [view, setView] = React.useState<"graph" | "table">("graph");
  const [selEntity, setSelEntity] = React.useState<string | null>(null);
  const [selEdge, setSelEdge] = React.useState<string | null>(null);
  const [entityEditor, setEntityEditor] = React.useState<{ open: boolean; key?: string | null }>({ open: false });
  const [relEditor, setRelEditor] = React.useState<{ open: boolean; rel?: Relationship | null; preset?: { source?: string; target?: string } | null }>({ open: false });
  const domains = useDomains();
  const graph = useGraph(domain);
  const rels = useRelationships();
  const editEntity = useEntity(entityEditor.key ?? null);
  const domainMap = React.useMemo(() => Object.fromEntries((domains.data ?? []).map((d) => [d.key, d])), [domains.data]);
  const selectedRel = (rels.data ?? []).find((r) => String(r.id) === selEdge) ?? null;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        icon={<Network className="size-4" />}
        title="Ontology"
        description="Business entities, their attributes and relationships across domains. Each relationship is resolved by a governed, read-only query implementation."
        actions={
          <>
            <NativeSelect value={domain} onChange={(e) => setDomain(e.target.value)} className="w-52" aria-label="Domain">
              <option value="all">All domains</option>
              {(domains.data ?? []).map((d) => (
                <option key={d.key} value={d.key}>
                  {d.name}
                </option>
              ))}
            </NativeSelect>
            <div className="flex rounded-md border bg-white p-0.5">
              <Button size="sm" variant={view === "graph" ? "secondary" : "ghost"} onClick={() => setView("graph")}>
                <Waypoints /> Graph
              </Button>
              <Button size="sm" variant={view === "table" ? "secondary" : "ghost"} onClick={() => setView("table")}>
                <Table2 /> Table
              </Button>
            </div>
            <Button variant="outline" onClick={() => setRelEditor({ open: true, rel: null, preset: selEntity ? { source: selEntity } : null })}>
              <GitBranch /> New relationship
            </Button>
            <Button onClick={() => setEntityEditor({ open: true, key: null })}>
              <Plus /> New entity
            </Button>
          </>
        }
      />
      {view === "graph" ? (
        <div className="relative flex min-h-0 flex-1">
          <div className="relative min-w-0 flex-1 bg-slate-50">
            {graph.isLoading && <Loading className="p-6" />}
            {graph.error && <div className="p-6"><ErrorState error={graph.error} /></div>}
            {graph.data && (
              <OntologyGraph
                graph={graph.data}
                domains={domainMap}
                selectedEntity={selEntity}
                selectedEdge={selEdge}
                onSelectEntity={(k) => {
                  setSelEntity(k);
                  if (k) setSelEdge(null);
                }}
                onSelectEdge={(id) => {
                  setSelEdge(id);
                  if (id) setSelEntity(null);
                }}
                onConnect={(s, t) => setRelEditor({ open: true, rel: null, preset: { source: s, target: t } })}
              />
            )}
            <Legend domains={domainMap} />
          </div>
          {(selEntity || selectedRel) && (
            <aside className="w-[420px] shrink-0 overflow-y-auto border-l bg-white">
              {selEntity && <EntityPanel entityKey={selEntity} onClose={() => setSelEntity(null)} onEdit={() => setEntityEditor({ open: true, key: selEntity })} onSelectRel={(id) => { setSelEntity(null); setSelEdge(String(id)); }} onAddRel={() => setRelEditor({ open: true, rel: null, preset: { source: selEntity } })} />}
              {selectedRel && <RelationshipPanel rel={selectedRel} onClose={() => setSelEdge(null)} onEdit={() => setRelEditor({ open: true, rel: selectedRel })} onSelectEntity={(k) => { setSelEdge(null); setSelEntity(k); }} />}
            </aside>
          )}
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto p-6">
          <OntologyTables domain={domain} onEditEntity={(k) => setEntityEditor({ open: true, key: k })} onEditRel={(r) => setRelEditor({ open: true, rel: r })} />
        </div>
      )}
      <EntityEditor
        open={entityEditor.open && (!entityEditor.key || !!editEntity.data)}
        onOpenChange={(v) => setEntityEditor({ open: v, key: v ? entityEditor.key : null })}
        entity={entityEditor.key ? editEntity.data : null}
        onSaved={(e) => { setSelEdge(null); setSelEntity(e.key); }}
      />
      <RelationshipEditor open={relEditor.open} onOpenChange={(v) => setRelEditor({ ...relEditor, open: v })} relationship={relEditor.rel} preset={relEditor.preset} onSaved={(r) => { setSelEntity(null); setSelEdge(String(r.id)); }} />
    </div>
  );
}

function Legend({ domains }: { domains: Record<string, { name: string; color: string }> }) {
  return (
    <div className="pointer-events-none absolute bottom-3 left-14 flex max-w-[60%] flex-wrap items-center gap-x-4 gap-y-1 rounded-md border bg-white/95 px-3 py-1.5 text-[11px] text-slate-600 shadow-sm">
      {Object.entries(domains).map(([k, d]) => (
        <div key={k} className="flex items-center gap-2">
          <span className="h-3 w-1 rounded-sm" style={{ background: d.color }} />
          {d.name}
        </div>
      ))}
      <div className="flex items-center gap-2"><span className="h-0.5 w-5 bg-slate-500" /> Relationship</div>
      <div className="flex items-center gap-2"><span className="h-0.5 w-5 bg-violet-600" /> Custom</div>
      <div className="flex items-center gap-2"><span className="h-0.5 w-5 border-t-2 border-dashed border-slate-400" /> Inactive</div>
      <div className="flex items-center gap-2"><span className="h-0.5 w-5 bg-red-600" /> No implementation</div>
      <div className="text-slate-400">Drag between entity handles to create a relationship.</div>
    </div>
  );
}

function PanelHeader({ title, sub, onClose, actions }: { title: React.ReactNode; sub?: React.ReactNode; onClose: () => void; actions?: React.ReactNode }) {
  return (
    <div className="sticky top-0 z-10 border-b bg-white px-4 py-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="text-[14px] font-semibold text-slate-900">{title}</div>
          {sub && <div className="mt-1 flex flex-wrap items-center gap-1.5">{sub}</div>}
        </div>
        <Button size="icon-sm" variant="ghost" onClick={onClose} aria-label="Close">
          <X />
        </Button>
      </div>
      {actions && <div className="mt-2 flex flex-wrap gap-1.5">{actions}</div>}
    </div>
  );
}

function EntityPanel({ entityKey, onClose, onEdit, onSelectRel, onAddRel }: { entityKey: string; onClose: () => void; onEdit: () => void; onSelectRel: (id: number) => void; onAddRel: () => void }) {
  const q = useEntity(entityKey);
  const del = useApiMutation(() => api.del(`/api/ontology/entities/${entityKey}`), { invalidate: [["graph"], ["entities"], ["relationships"]], success: "Entity deleted", onSuccess: onClose });
  const e = q.data;
  if (q.isLoading || !e) return <Loading className="p-4" />;
  return (
    <div>
      <PanelHeader
        title={e.name}
        sub={
          <>
            <DomainBadge domain={e.domain} />
            {e.secondary_domains?.map((d) => <DomainBadge key={d} domain={d} />)}
            {e.is_custom && <Badge variant="violet">custom</Badge>}
          </>
        }
        onClose={onClose}
        actions={
          <>
            <Button size="sm" variant="outline" onClick={onEdit}><Pencil /> Edit</Button>
            <Button size="sm" variant="outline" onClick={onAddRel}><GitBranch /> Add relationship</Button>
            <Button size="sm" variant="ghost" className="text-red-600" onClick={() => confirmDelete(`entity ${e.name}`) && del.mutate(undefined)}><Trash2 /> Delete</Button>
            <Link to={`/admin/explorer?entity=${e.key}`}><Button size="sm" variant="ghost"><Table2 /> Browse data</Button></Link>
          </>
        }
      />
      <div className="space-y-4 p-4">
        <p className="text-[13px] text-slate-600">{e.description}</p>
        <KeyValue
          items={[
            ["Business definition", e.business_definition || "—"],
            ["Source", <span className="font-mono text-xs">{e.provider} · {e.source_table}</span>],
            ["Primary key", <span className="font-mono text-xs">{e.primary_key}</span>],
            ["Display attribute", e.display_attribute ?? "—"],
            ["Synonyms", <TagList items={e.synonyms} />],
          ]}
        />
        <div>
          <div className="mb-1.5 text-xs font-semibold text-slate-700">Attributes ({e.attributes.length})</div>
          <div className="overflow-hidden rounded-md border">
            <Table>
              <THead><TR><TH>Column</TH><TH>Type</TH><TH>Description</TH></TR></THead>
              <TBody>
                {e.attributes.map((a) => (
                  <TR key={a.column_name}>
                    <TD className="font-mono text-[11px]">{a.column_name}{a.is_primary_key ? " 🔑" : ""}{a.is_important ? " ★" : ""}</TD>
                    <TD className="text-[11px]">{a.data_type}</TD>
                    <TD className="text-[11px] text-slate-600">{a.description}{a.synonyms?.length ? ` (${a.synonyms.join(", ")})` : ""}</TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-xs font-semibold text-slate-700">Relationships ({e.relationships?.length ?? 0})</div>
          <div className="space-y-1">
            {(e.relationships ?? []).map((r) => (
              <button key={r.id} onClick={() => onSelectRel(r.id)} className="flex w-full items-center gap-1.5 rounded-md border px-2 py-1.5 text-left text-xs hover:bg-slate-50">
                <code className="text-slate-600">{r.source_entity}</code>
                <span className="font-semibold text-blue-700">{r.name}</span>
                <code className="text-slate-600">{r.target_entity}</code>
                <span className="ml-auto">{!r.active ? <StatusBadge status="inactive" /> : r.is_custom ? <Badge variant="violet">custom</Badge> : null}</span>
              </button>
            ))}
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-xs font-semibold text-slate-700">Used by capabilities ({e.capabilities?.length ?? 0})</div>
          <div className="flex flex-wrap gap-1">
            {(e.capabilities ?? []).map((c) => (
              <Link key={c.id} to={`/admin/catalog/${c.id}`}><Badge variant="blue">{c.id} · {c.name}</Badge></Link>
            ))}
            {!e.capabilities?.length && <span className="text-xs text-muted-foreground">None yet. The agent can still use this entity through ad-hoc analysis.</span>}
          </div>
        </div>
      </div>
    </div>
  );
}

function confirmDelete(what: string) {
  return window.confirm(`Delete ${what}? This cannot be undone.`);
}

function RelationshipPanel({ rel, onClose, onEdit, onSelectEntity }: { rel: Relationship; onClose: () => void; onEdit: () => void; onSelectEntity: (k: string) => void }) {
  const [preview, setPreview] = React.useState<{ columns: string[]; rows: any[]; row_count: number; sql: string; duration_ms: number } | null>(null);
  const [ids, setIds] = React.useState("");
  const toggle = useApiMutation(
    () => api.put(`/api/ontology/relationships/${rel.id}`, { name: rel.name, source_entity: rel.source_entity, target_entity: rel.target_entity, description: rel.description, cardinality: rel.cardinality, domain: rel.domain, active: !rel.active, implementation: null }),
    { invalidate: [["relationships"], ["graph"]], success: rel.active ? "Relationship deactivated" : "Relationship activated" },
  );
  const del = useApiMutation(() => api.del(`/api/ontology/relationships/${rel.id}`), { invalidate: [["relationships"], ["graph"]], success: "Relationship deleted", onSuccess: onClose });
  async function run() {
    try {
      const source_ids = ids.split(",").map((s) => s.trim()).filter(Boolean);
      setPreview(await api.post(`/api/ontology/relationships/${rel.id}/execute`, { limit: 50, source_ids: source_ids.length ? source_ids : null }));
    } catch (e: any) {
      toast.error(e.message);
    }
  }
  return (
    <div>
      <PanelHeader
        title={<span className="font-mono text-[13px]">{rel.name}</span>}
        sub={
          <>
            <button className="text-xs text-blue-700 hover:underline" onClick={() => onSelectEntity(rel.source_entity)}>{rel.source_entity}</button>
            <span className="text-xs text-slate-400">→</span>
            <button className="text-xs text-blue-700 hover:underline" onClick={() => onSelectEntity(rel.target_entity)}>{rel.target_entity}</button>
            <Badge variant="outline">{rel.cardinality}</Badge>
            <DomainBadge domain={rel.domain} />
            {rel.is_custom && <Badge variant="violet">custom</Badge>}
            {!rel.active && <StatusBadge status="inactive" />}
          </>
        }
        onClose={onClose}
        actions={
          <>
            <Button size="sm" variant="outline" onClick={onEdit}><Pencil /> Edit</Button>
            <Button size="sm" variant="outline" onClick={() => toggle.mutate(undefined)}><Power /> {rel.active ? "Deactivate" : "Activate"}</Button>
            <Button size="sm" variant="ghost" className="text-red-600" onClick={() => confirmDelete(`relationship ${rel.key}`) && del.mutate(undefined)}><Trash2 /> Delete</Button>
          </>
        }
      />
      <div className="space-y-4 p-4">
        <p className="text-[13px] text-slate-600">{rel.description || "No description."}</p>
        <div className="font-mono text-[11px] text-muted-foreground">{rel.key}</div>
        {rel.implementation ? (
          <>
            <SqlBlock sql={rel.implementation.query_template} title={`Implementation v${rel.implementation.version} · ${rel.implementation.provider}`} meta={<span>{rel.implementation.source_key} → {rel.implementation.target_key}</span>} />
            <div className="space-y-2">
              <div className="flex gap-2">
                <Input placeholder={`Optional ${rel.source_entity} IDs, comma-separated`} value={ids} onChange={(e) => setIds(e.target.value)} />
                <Button size="sm" onClick={run}><Play /> Execute</Button>
              </div>
              {preview && (
                <>
                  <div className="text-[11px] text-muted-foreground">{preview.row_count} rows · {preview.duration_ms} ms</div>
                  <DataTable columns={preview.columns} rows={preview.rows} maxRows={20} />
                </>
              )}
            </div>
            {rel.implementations.length > 1 && (
              <div>
                <div className="mb-1 text-xs font-semibold text-slate-700">Version history</div>
                <div className="space-y-1">
                  {rel.implementations.map((i) => (
                    <div key={i.id} className="flex items-center gap-2 text-xs">
                      <Badge variant={i.active ? "green" : "secondary"}>v{i.version}</Badge>
                      <span className="truncate font-mono text-[11px] text-slate-500">{i.query_template.split("\n")[0]}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        ) : (
          <div className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800">This relationship has no active implementation, so the agent cannot traverse it. Edit it to add a SQL implementation.</div>
        )}
      </div>
    </div>
  );
}

function OntologyTables({ domain, onEditEntity, onEditRel }: { domain: string; onEditEntity: (k: string) => void; onEditRel: (r: Relationship) => void }) {
  const ents = useEntities(domain);
  const rels = useRelationships();
  const [filter, setFilter] = React.useState("");
  const f = filter.toLowerCase();
  const entKeys = new Set((ents.data ?? []).map((e) => e.key));
  const relRows = (rels.data ?? []).filter((r) => (domain === "all" || entKeys.has(r.source_entity) || entKeys.has(r.target_entity)) && (!f || r.key.includes(f)));
  return (
    <Tabs defaultValue="entities">
      <div className="mb-3 flex items-center gap-3">
        <TabsList>
          <TabsTrigger value="entities">Entities ({ents.data?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="relationships">Relationships ({relRows.length})</TabsTrigger>
        </TabsList>
        <Input placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} className="w-64" />
      </div>
      <TabsContent value="entities">
        <Card className="overflow-hidden">
          <Table>
            <THead><TR><TH>Entity</TH><TH>Domain</TH><TH>Source table</TH><TH>Primary key</TH><TH>Attributes</TH><TH>Synonyms</TH><TH /></TR></THead>
            <TBody>
              {(ents.data ?? []).filter((e) => !f || e.name.toLowerCase().includes(f) || e.key.includes(f)).map((e) => (
                <TR key={e.key}>
                  <TD><div className="font-medium text-slate-800">{e.name}{e.is_custom && <Badge variant="violet" className="ml-1.5">custom</Badge>}</div><div className="font-mono text-[10.5px] text-muted-foreground">{e.key}</div></TD>
                  <TD><DomainBadge domain={e.domain} /></TD>
                  <TD className="font-mono text-xs">{e.source_table}</TD>
                  <TD className="font-mono text-xs">{e.primary_key}</TD>
                  <TD className="tabular-nums">{e.attributes?.length ?? 0}</TD>
                  <TD className="max-w-[220px] truncate text-xs text-slate-600">{(e.synonyms ?? []).join(", ")}</TD>
                  <TD><Button size="sm" variant="ghost" onClick={() => onEditEntity(e.key)}><Pencil /> Edit</Button></TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </Card>
      </TabsContent>
      <TabsContent value="relationships">
        <Card className="overflow-hidden">
          <Table>
            <THead><TR><TH>Source</TH><TH>Relationship</TH><TH>Target</TH><TH>Cardinality</TH><TH>Domain</TH><TH>Implementation</TH><TH>Status</TH><TH /></TR></THead>
            <TBody>
              {relRows.map((r) => (
                <TR key={r.id}>
                  <TD className="font-mono text-xs">{r.source_entity}</TD>
                  <TD><span className="font-semibold text-blue-700">{r.name}</span>{r.is_custom && <Badge variant="violet" className="ml-1.5">custom</Badge>}</TD>
                  <TD className="font-mono text-xs">{r.target_entity}</TD>
                  <TD className="text-xs">{r.cardinality}</TD>
                  <TD><DomainBadge domain={r.domain} /></TD>
                  <TD className="text-xs">{r.implementation ? `SQL v${r.implementation.version}` : <span className="text-red-700">missing</span>}</TD>
                  <TD><StatusBadge status={r.active ? "active" : "inactive"} /></TD>
                  <TD><Button size="sm" variant="ghost" onClick={() => onEditRel(r)}><Pencil /> Edit</Button></TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </Card>
      </TabsContent>
    </Tabs>
  );
}
