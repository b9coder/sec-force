/* Security Context Management: SME-managed definitions, classification criteria, risk rules, interpretation guidance
   and policies. Each is a versioned registry item; agents use only published versions inside their effective window. */
import * as React from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, BookMarked, FlaskConical, Plus, Search } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { useRegistry } from "@shared/hooks/studio";
import type { StudioItem } from "@shared/types";
import {
  Badge, Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect,
  Table, TBody, TD, TH, THead, TR, Tabs, TabsList, TabsTrigger, Textarea,
} from "@shared/components/ui";
import { EmptyState, ErrorState, Loading, PageBody, PageHeader, StatCard, StatusBadge } from "@shared/components/common";
import { timeAgo } from "@shared/lib/utils";
import { IdentityPicker } from "@/pages/Studio/IdentityPicker";
import { CATEGORY_TEMPLATES, type ContextPreview, KIND, useContextMeta, useContextOverview } from "./model";

function NewDefinitionDialog({ open, onOpenChange, category }: { open: boolean; onOpenChange: (v: boolean) => void; category: string }) {
  const nav = useNavigate();
  const meta = useContextMeta();
  const [f, setF] = React.useState({ key: "", name: "", domain: "vulnerability", description: "", owner: "", category });
  React.useEffect(() => {
    if (open) setF({ key: "", name: "", domain: "vulnerability", description: "", owner: "", category: category || "security_definition" });
  }, [open, category]);
  const create = useApiMutation(
    () => api.post<StudioItem>(`/api/studio/${KIND}`, { key: f.key, name: f.name, domain: f.domain || null, description: f.description, owner: f.owner,
      spec: { ...CATEGORY_TEMPLATES[f.category], definition: f.description }, change_note: "Created" }),
    { invalidate: [["studio"]], success: (a) => `Draft ${a.key} v${a.version} created`, onSuccess: (a) => { onOpenChange(false); nav(`/admin/security-context/${encodeURIComponent(a.key)}`); } },
  );
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>New security context definition</DialogTitle>
          <DialogDescription>It starts as a draft. Add the definition and conditions, validate and test it, then submit it for approval. Agents only use it once it is published.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Category" className="sm:col-span-2" hint={meta.data?.categories.find((c) => c.key === f.category)?.help}>
            <NativeSelect value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
              {(meta.data?.categories ?? []).map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Key" hint="lower case, e.g. vm.criteria.crown_jewel"><Input className="font-mono" value={f.key} onChange={(e) => setF({ ...f, key: e.target.value.toLowerCase() })} /></Field>
          <Field label="Name"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Security domain">
            <NativeSelect value={f.domain} onChange={(e) => setF({ ...f, domain: e.target.value })}>
              <option value="">All domains</option>
              {(meta.data?.domains ?? []).map((d) => <option key={d.key} value={d.key}>{d.name}</option>)}
            </NativeSelect>
          </Field>
          <Field label="SME owner"><Input value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })} placeholder="SME or team" /></Field>
          <Field label="Description" className="sm:col-span-2"><Textarea rows={2} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={() => create.mutate(undefined)} disabled={!f.key || !f.name || create.isPending}>Create draft</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RetrievalPreview() {
  const [question, setQuestion] = React.useState("Identify the 10 most concerning applications based on vulnerability exposure.");
  const [res, setRes] = React.useState<ContextPreview | null>(null);
  const run = useApiMutation(() => api.post<ContextPreview>("/api/studio/context/preview", { question }), { onSuccess: setRes });
  return (
    <div className="space-y-2 rounded-lg border bg-white p-3" data-testid="context-preview">
      <div className="flex items-center gap-2 text-sm font-semibold text-slate-800"><FlaskConical className="size-4 text-violet-600" /> What would the agent use?</div>
      <p className="text-xs text-slate-600">Ask a question to see which published definitions the agent retrieves for it, and why. Only the relevant ones are selected; nothing is run.</p>
      <div className="flex gap-2">
        <Input value={question} onChange={(e) => setQuestion(e.target.value)} aria-label="Question" />
        <Button onClick={() => run.mutate(undefined)} disabled={!question.trim() || run.isPending}>Preview</Button>
      </div>
      {res && (
        <div className="space-y-1.5 text-xs">
          <p className="text-slate-500">
            {res.selected.length} of {res.considered} published definitions selected for {res.entities.join(", ").replace(/_/g, " ") || "this question"}
            {res.excluded_by_domain ? ` (${res.excluded_by_domain} out of scope by domain)` : ""}.
          </p>
          {!res.selected.length && <p className="text-slate-600">Nothing published applies. Sample definitions stay out of answers until they are approved and published.</p>}
          {res.selected.map((s) => (
            <div key={s.key} className="rounded border px-2 py-1">
              <Link className="font-medium text-blue-700 hover:underline" to={`/admin/security-context/${encodeURIComponent(s.key)}`}>{s.name}</Link>{" "}
              <Badge variant="outline">v{s.version}</Badge> <span className="text-slate-500">{s.category_label}</span> {s.sample && <Badge variant="amber">sample</Badge>}
              <div className="text-slate-500">{s.why.join("; ")}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function SecurityContextListPage() {
  const [category, setCategory] = React.useState("all");
  const [q, setQ] = React.useState("");
  const [status, setStatus] = React.useState("");
  const [domain, setDomain] = React.useState("");
  const [creating, setCreating] = React.useState(false);
  const meta = useContextMeta();
  const overview = useContextOverview();
  const params = new URLSearchParams({ ...(q ? { q } : {}), ...(status ? { status } : {}), ...(domain ? { domain } : {}) }).toString();
  const list = useRegistry(KIND, params ? `?${params}` : "");
  const rows = (list.data ?? []).filter((a) => category === "all" || a.spec?.category === category);
  const catLabel = Object.fromEntries((meta.data?.categories ?? []).map((c) => [c.key, c.label]));
  const o = overview.data;
  return (
    <>
      <PageHeader
        icon={<BookMarked className="size-4" />}
        title="Security Context Management"
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/admin" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Admin</Link>
            <span>SME-managed security definitions, classification criteria, risk rules, interpretation guidance and policies. Agents use only approved, published versions.</span>
          </span>
        }
        actions={
          <>
            <IdentityPicker />
            <Button onClick={() => setCreating(true)}><Plus /> New definition</Button>
          </>
        }
      />
      <PageBody className="space-y-4">
        {o && (
          <div className="grid gap-3 sm:grid-cols-4">
            <StatCard label="Definitions" value={o.total} />
            <StatCard label="In use by agents" value={o.in_use_by_agents} tone="green" sub="published and in effect today" />
            <StatCard label="Pending approval" value={o.pending_approval} tone="amber" sub="in review or approved, not yet published" />
            <StatCard label="Sample content" value={o.samples} sub="illustrative, not enterprise policy" />
          </div>
        )}
        {!!o?.samples && (
          <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            The Vulnerability Management definitions installed with the product are <b>sample content pending SME approval</b>. They are not enterprise
            security policy, and agents do not use them until an approver reviews, approves and publishes each one.
          </div>
        )}
        <Tabs value={category} onValueChange={setCategory}>
          <TabsList className="flex-wrap">
            <TabsTrigger value="all">All {o ? `(${o.total})` : ""}</TabsTrigger>
            {(o?.categories ?? meta.data?.categories.map((c) => ({ ...c, total: 0 })) ?? []).filter((c) => c.key !== "uncategorised" || c.total).map((c) => (
              <TabsTrigger key={c.key} value={c.key}>{c.label} {o ? `(${c.total})` : ""}</TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
        {category !== "all" && <p className="text-xs text-slate-600">{meta.data?.categories.find((c) => c.key === category)?.help}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-72">
            <Search className="absolute left-2 top-2 size-4 text-slate-400" />
            <Input className="pl-8" placeholder="Search names, descriptions, keywords" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <NativeSelect className="w-44" value={domain} onChange={(e) => setDomain(e.target.value)} aria-label="Domain">
            <option value="">Any domain</option>
            {(meta.data?.domains ?? []).map((d) => <option key={d.key} value={d.key}>{d.name}</option>)}
          </NativeSelect>
          <NativeSelect className="w-40" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
            <option value="">Any status</option>
            {["draft", "in_review", "approved", "published", "retired", "inactive", "rejected"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
          </NativeSelect>
        </div>
        {list.isLoading ? <Loading rows={6} /> : list.error ? <ErrorState error={list.error} retry={list.refetch} /> : !rows.length ? (
          <EmptyState title="No definitions here yet" description="Create one, or change the filters." />
        ) : (
          <Table>
            <THead>
              <TR><TH>Name</TH><TH>Category</TH><TH>Domain</TH><TH>Applies to</TH><TH>Latest</TH><TH>Live</TH><TH>Effective</TH><TH>SME owner</TH><TH>Updated</TH></TR>
            </THead>
            <TBody>
              {rows.map((a) => (
                <TR key={a.key}>
                  <TD className="max-w-xs whitespace-normal">
                    <Link className="font-medium text-blue-700 hover:underline" to={`/admin/security-context/${encodeURIComponent(a.key)}`}>{a.name}</Link>
                    {a.spec?.sample && <Badge variant="amber" className="ml-1.5">sample</Badge>}
                    <div className="font-mono text-[10.5px] text-slate-400">{a.key}</div>
                  </TD>
                  <TD className="text-xs">{catLabel[a.spec?.category] ?? a.spec?.category ?? "—"}</TD>
                  <TD className="text-xs">{a.domain ?? "all"}</TD>
                  <TD className="text-xs">{(a.spec?.applies_to?.entity ?? "—").replace(/_/g, " ")}</TD>
                  <TD><span className="mr-1 text-xs text-slate-500">v{a.version}</span><StatusBadge status={a.status} /></TD>
                  <TD className="text-xs">{a.published_version ? `v${a.published_version}` : <span className="text-slate-400">none</span>}</TD>
                  <TD className="text-xs text-slate-500">{a.effective_from || a.effective_to ? `${a.effective_from ?? "…"} to ${a.effective_to ?? "…"}` : "open"}</TD>
                  <TD className="text-xs">{a.owner}</TD>
                  <TD className="text-xs text-slate-500">{timeAgo(a.updated_at)}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
        <RetrievalPreview />
      </PageBody>
      <NewDefinitionDialog open={creating} onOpenChange={setCreating} category={category === "all" ? "security_definition" : category} />
    </>
  );
}
