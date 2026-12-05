import * as React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Plus, Search } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation, useDomains } from "@shared/hooks/queries";
import { useRegistry } from "@shared/hooks/studio";
import type { StudioItem } from "@shared/types";
import { Badge, Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect, Table, TBody, TD, TH, THead, TR, Textarea } from "@shared/components/ui";
import { EmptyState, ErrorState, Loading, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { timeAgo } from "@shared/lib/utils";
import { KIND_MAP } from "./kinds";
import { IdentityPicker } from "./IdentityPicker";
import { GlossaryForm } from "./GlossaryForm";

function safeParse(t: string): Record<string, any> {
  try { return JSON.parse(t || "{}"); } catch { return {}; }
}

const SIBLINGS: Record<string, string[]> = { query_template: ["query_template", "data_source"], data_source: ["query_template", "data_source"],
  capability_revision: ["capability_revision", "playbook_revision"], playbook_revision: ["capability_revision", "playbook_revision"] };

export function JsonEditor({ value, onChange, rows = 14 }: { value: string; onChange: (v: string) => void; rows?: number }) {
  let err: string | null = null;
  try {
    JSON.parse(value || "{}");
  } catch (e: any) {
    err = e.message;
  }
  return (
    <div>
      <Textarea rows={rows} className={`font-mono text-[11.5px] ${err ? "border-red-400" : ""}`} value={value} onChange={(e) => onChange(e.target.value)} spellCheck={false} />
      {err && <p className="mt-1 text-[11px] text-red-700">{err}</p>}
    </div>
  );
}

function NewItemDialog({ kind, open, onOpenChange }: { kind: string; open: boolean; onOpenChange: (v: boolean) => void }) {
  const meta = KIND_MAP[kind];
  const nav = useNavigate();
  const domains = useDomains();
  const [f, setF] = React.useState({ key: "", name: "", domain: "", description: "", owner: "", spec: "" });
  React.useEffect(() => {
    if (open) setF({ key: "", name: "", domain: "", description: "", owner: "", spec: JSON.stringify(meta?.template ?? {}, null, 2) });
  }, [open, kind]);
  const create = useApiMutation(
    () => api.post<StudioItem>(`/api/studio/${kind}`, { ...f, domain: f.domain || null, spec: JSON.parse(f.spec || "{}"), change_note: "Created" }),
    { invalidate: [["studio"]], success: (a) => `Draft ${a.key} v${a.version} created`, onSuccess: (a) => { onOpenChange(false); nav(`/admin/studio/${kind}/${encodeURIComponent(a.key)}`); } },
  );
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>New {meta?.label.toLowerCase()}</DialogTitle>
          <DialogDescription>It starts as a draft. Validate and test it, then submit it for approval; agents only use it once it is published.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Key" hint="lower case, e.g. patch_debt or vm.open_by_team"><Input className="font-mono" value={f.key} onChange={(e) => setF({ ...f, key: e.target.value.toLowerCase() })} /></Field>
          <Field label="Name"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Domain">
            <NativeSelect value={f.domain} onChange={(e) => setF({ ...f, domain: e.target.value })}>
              <option value="">Shared / all domains</option>
              {(domains.data ?? []).map((d) => <option key={d.key} value={d.key}>{d.name}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Owner"><Input value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })} placeholder="SME or team" /></Field>
          <Field label="Description" className="sm:col-span-2"><Textarea rows={2} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
          {kind === "glossary_term" ? (
            <div className="sm:col-span-2"><GlossaryForm spec={safeParse(f.spec)} termName={f.name} onChange={(o) => setF({ ...f, spec: JSON.stringify(o, null, 2) })} /></div>
          ) : (
            <Field label="Definition (JSON)" className="sm:col-span-2"><JsonEditor value={f.spec} onChange={(v) => setF({ ...f, spec: v })} /></Field>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={() => create.mutate(undefined)} disabled={!f.key || !f.name || create.isPending}>Create draft</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function RegistryListPage() {
  const { kind = "glossary_term" } = useParams();
  const meta = KIND_MAP[kind];
  const [q, setQ] = React.useState("");
  const [status, setStatus] = React.useState("");
  const [creating, setCreating] = React.useState(false);
  const params = new URLSearchParams({ ...(q ? { q } : {}), ...(status ? { status } : {}) }).toString();
  const list = useRegistry(kind, params ? `?${params}` : "");
  if (!meta) return <PageBody><ErrorState error={`Unknown registry '${kind}'`} /></PageBody>;
  const cols = meta.columns ?? [];
  const revisions = kind.endsWith("_revision");
  return (
    <>
      <PageHeader
        icon={<meta.icon className="size-4" />}
        title={meta.plural}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/admin" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Admin</Link>
            <span>{meta.description}</span>
          </span>
        }
        actions={
          <>
            <IdentityPicker />
            {!revisions && <Button onClick={() => setCreating(true)}><Plus /> New {meta.label.toLowerCase()}</Button>}
          </>
        }
      />
      <PageBody className="space-y-3">
        {SIBLINGS[kind] && (
          <div className="flex gap-1">
            {SIBLINGS[kind].map((k) => (
              <Link key={k} to={`/admin/studio/${k}`}>
                <Badge variant={k === kind ? "violet" : "outline"} className="px-3 py-1 text-xs">{KIND_MAP[k].plural}</Badge>
              </Link>
            ))}
          </div>
        )}
        <div className="flex items-center gap-2">
          <div className="relative w-72">
            <Search className="absolute left-2 top-2 size-4 text-slate-400" />
            <Input className="pl-8" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <NativeSelect className="w-40" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Any status</option>
            {["draft", "in_review", "approved", "published", "inactive", "rejected"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
          </NativeSelect>
        </div>
        {list.isLoading ? <Loading rows={6} /> : list.error ? <ErrorState error={list.error} retry={list.refetch} /> : !list.data?.length ? (
          <EmptyState title={`No ${meta.plural.toLowerCase()} yet`} description={revisions ? "Edits to published items appear here as draft revisions." : undefined} />
        ) : (
          <Table>
            <THead>
              <TR><TH>Name</TH><TH>Key</TH><TH>Domain</TH>{cols.map((c) => <TH key={c.key}>{c.label}</TH>)}<TH>Latest</TH><TH>Live</TH><TH>Owner</TH><TH>Updated</TH></TR>
            </THead>
            <TBody>
              {list.data.map((a) => (
                <TR key={a.key}>
                  <TD><Link className="font-medium text-blue-700 hover:underline" to={`/admin/studio/${kind}/${encodeURIComponent(a.key)}`}>{a.name}</Link></TD>
                  <TD className="font-mono text-[11px]">{a.key}</TD>
                  <TD>{a.domain ?? "shared"}</TD>
                  {cols.map((c) => <TD key={c.key} className="max-w-md truncate text-xs text-slate-600">{String(a.spec?.[c.key] ?? "—")}</TD>)}
                  <TD><span className="mr-1 text-xs text-slate-500">v{a.version}</span><StatusBadge status={a.status} /></TD>
                  <TD className="text-xs">{a.published_version ? `v${a.published_version}` : <span className="text-slate-400">none</span>}</TD>
                  <TD className="text-xs">{a.owner}</TD>
                  <TD className="text-xs text-slate-500">{timeAgo(a.updated_at)}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
      </PageBody>
      <NewItemDialog kind={kind} open={creating} onOpenChange={setCreating} />
    </>
  );
}

