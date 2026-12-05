import * as React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Archive, ArrowLeft, Eye, EyeOff, MessageSquareText, Plus, RotateCcw, Rocket, Save, Send, Trash2, Undo2, X } from "lucide-react";
import { api } from "@shared/services/api";
import { useAdminPrompt, useAdminPrompts } from "@shared/hooks/prompts";
import { useCapabilities } from "@shared/hooks/queries";
import type { PromptDetail, PromptItem, PromptVariable } from "@shared/types";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Field, Input, NativeSelect, Switch, Table, TBody, TD, TH, THead, TR, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@shared/components/ui";
import { ErrorState, ListInput, Loading, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { PromptCard } from "@shared/components/prompts/PromptCard";
import { IdentityPicker } from "@/pages/Studio/IdentityPicker";
import { EXECUTION_TYPE_LABELS, PROMPT_ICONS, placeholders, promptIcon, resolvePromptText } from "@shared/lib/prompts";
import { formatDateTime } from "@shared/lib/utils";
import { AppLink } from "@shared/lib/apps";

const ROLES = ["admin", "sme", "approver", "analyst", "contractor"];

type Form = {
  title: string; text: string; description: string; domain: string; category: string; tags: string[]; icon: string;
  visibility: "organization" | "roles"; audience_roles: string[]; execution_type: string; default_time_window: string;
  expected_outcome: string; variables: PromptVariable[]; capability_ids: string[]; owner: string; is_featured: boolean;
  featured_order: number; change_note: string;
};

const EMPTY: Form = {
  title: "", text: "", description: "", domain: "cross_domain", category: "General", tags: [], icon: "message-square", visibility: "organization",
  audience_roles: [], execution_type: "descriptive", default_time_window: "", expected_outcome: "", variables: [], capability_ids: [], owner: "",
  is_featured: false, featured_order: 0, change_note: "",
};

const fromPrompt = (p: PromptItem): Form => ({
  title: p.title, text: p.text, description: p.description, domain: p.domain, category: p.category, tags: p.tags, icon: p.icon ?? "message-square",
  visibility: p.visibility, audience_roles: p.audience_roles, execution_type: p.execution_type, default_time_window: p.default_time_window ?? "",
  expected_outcome: p.expected_outcome, variables: p.variables, capability_ids: p.capability_ids, owner: p.owner, is_featured: p.is_featured,
  featured_order: p.featured_order, change_note: "",
});

function errorList(e: any): string[] {
  const d = e?.details;
  return d?.errors?.length ? d.errors : [e?.message ?? "Request failed"];
}

function VariablesEditor({ value, onChange, text }: { value: PromptVariable[]; onChange: (v: PromptVariable[]) => void; text: string }) {
  const used = placeholders(text);
  const missing = used.filter((u) => !value.some((v) => v.name === u));
  const upd = (i: number, patch: Partial<PromptVariable>) => onChange(value.map((v, j) => (j === i ? { ...v, ...patch } : v)));
  return (
    <div className="space-y-2">
      {value.map((v, i) => (
        <div key={i} className="grid grid-cols-12 items-end gap-2 rounded-md border bg-slate-50 p-2">
          <Field label="Name" className="col-span-3"><Input className="font-mono text-xs" value={v.name} onChange={(e) => upd(i, { name: e.target.value.toLowerCase() })} /></Field>
          <Field label="Label" className="col-span-3"><Input value={v.label ?? ""} onChange={(e) => upd(i, { label: e.target.value })} /></Field>
          <Field label="Type" className="col-span-2">
            <NativeSelect value={v.type} onChange={(e) => upd(i, { type: e.target.value as PromptVariable["type"] })}>
              <option value="text">text</option><option value="number">number</option><option value="select">select</option>
            </NativeSelect>
          </Field>
          <Field label="Default" className="col-span-3"><Input value={v.default ?? ""} onChange={(e) => upd(i, { default: e.target.value || null })} /></Field>
          <div className="col-span-1 flex justify-end pb-1">
            <Button size="sm" variant="ghost" onClick={() => onChange(value.filter((_, j) => j !== i))} aria-label={`Remove variable ${v.name}`}><X /></Button>
          </div>
          {v.type === "select" && (
            <Field label="Options (comma separated)" className="col-span-6"><ListInput value={v.options ?? []} onChange={(o) => upd(i, { options: o })} /></Field>
          )}
          <Field label="Help text" className={v.type === "select" ? "col-span-4" : "col-span-10"}><Input value={v.description ?? ""} onChange={(e) => upd(i, { description: e.target.value })} /></Field>
          <label className="col-span-2 flex items-center gap-1.5 pb-1.5 text-xs text-slate-600">
            <Switch checked={!!v.required} onCheckedChange={(c) => upd(i, { required: c })} /> required
          </label>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" onClick={() => onChange([...value, { name: "", label: "", type: "text", required: true }])}><Plus /> Add variable</Button>
        {missing.map((m) => (
          <Button key={m} size="sm" variant="outline" onClick={() => onChange([...value, { name: m, label: m.replace(/_/g, " "), type: "text", required: true }])}>
            <Plus /> Define {`{{${m}}}`}
          </Button>
        ))}
        <span className="text-[11px] text-muted-foreground">Write {"{{name}}"} in the prompt text where a value goes.</span>
      </div>
    </div>
  );
}

function Preview({ f, domainLabel }: { f: Form; domainLabel: string }) {
  const p = { ...EMPTY, ...f, id: "preview", key: "preview", domain_label: domainLabel, tags: f.tags, icon: f.icon, variables: f.variables, is_favorite: false } as unknown as PromptItem;
  const defaults = Object.fromEntries(f.variables.map((v) => [v.name, v.default ?? ""]));
  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center gap-1.5"><Eye className="size-4" /> Preview</CardTitle></CardHeader>
      <CardContent className="space-y-3">
        <div>
          <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">Featured card (landing page)</div>
          <div className="rounded-lg bg-slate-50 p-3"><PromptCard prompt={p} variant="featured" onToggleFavorite={() => undefined} /></div>
        </div>
        <div>
          <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">Library and favorites card</div>
          <div className="rounded-lg bg-slate-50 p-3"><PromptCard prompt={p} onToggleFavorite={() => undefined} /></div>
        </div>
        <div>
          <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-slate-500">Sent to the agent{f.variables.length ? " (with defaults)" : ""}</div>
          <p className="rounded-md border bg-white px-3 py-2 text-[13px] text-slate-800">{f.text ? resolvePromptText(p, defaults) : <span className="text-slate-400">No text yet</span>}</p>
          <p className="mt-1 text-[11px] text-muted-foreground">The agent still interprets this, selects capabilities and plans as for any typed question.</p>
        </div>
      </CardContent>
    </Card>
  );
}

function DetailTabs({ d }: { d: PromptDetail }) {
  return (
    <Tabs defaultValue="versions">
      <TabsList>
        <TabsTrigger value="versions">Versions ({d.versions.length})</TabsTrigger>
        <TabsTrigger value="history">Change history</TabsTrigger>
        <TabsTrigger value="runs">Executions ({d.usage_count ?? 0})</TabsTrigger>
      </TabsList>
      <TabsContent value="versions">
        <Table>
          <THead><TR><TH>Version</TH><TH>Text</TH><TH>Note</TH><TH>By</TH><TH>When</TH></TR></THead>
          <TBody>
            {d.versions.map((v) => (
              <TR key={v.version}>
                <TD className="text-xs">v{v.version}{v.version === d.version && <Badge variant="blue" className="ml-1">current</Badge>}</TD>
                <TD className="max-w-md text-xs text-slate-700">{v.snapshot.text}</TD>
                <TD className="text-xs text-slate-500">{v.change_note}</TD>
                <TD className="text-xs">{v.created_by}</TD>
                <TD className="text-xs text-slate-500">{formatDateTime(v.created_at)}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
      </TabsContent>
      <TabsContent value="history">
        <Table>
          <THead><TR><TH>When</TH><TH>Action</TH><TH>Version</TH><TH>By</TH><TH>Details</TH></TR></THead>
          <TBody>
            {d.history.map((h, i) => (
              <TR key={i}>
                <TD className="text-xs text-slate-500">{formatDateTime(h.at)}</TD>
                <TD><Badge variant="outline">{h.action}</Badge></TD>
                <TD className="text-xs">{h.version ? `v${h.version}` : "—"}</TD>
                <TD className="text-xs">{h.actor} <span className="text-slate-400">({h.role})</span></TD>
                <TD className="max-w-md truncate text-xs text-slate-500">{Object.entries(h.details).filter(([k]) => k !== "title").map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`).join(" · ")}</TD>
              </TR>
            ))}
          </TBody>
        </Table>
      </TabsContent>
      <TabsContent value="runs">
        {!d.recent_executions.length ? <p className="text-xs text-muted-foreground">Not executed yet.</p> : (
          <Table>
            <THead><TR><TH>When</TH><TH>Version</TH><TH>User</TH><TH>Outcome</TH><TH>Investigation</TH></TR></THead>
            <TBody>
              {d.recent_executions.map((u) => (
                <TR key={u.id}>
                  <TD className="text-xs text-slate-500">{formatDateTime(u.executed_at)}</TD>
                  <TD className="text-xs">v{u.version}</TD>
                  <TD className="text-xs">{u.user_id}</TD>
                  <TD><StatusBadge status={u.outcome} /></TD>
                  <TD className="text-xs">{u.investigation_id ? <AppLink className="text-blue-700 hover:underline" to={`/investigations/${u.investigation_id}`}>{u.investigation_id}</AppLink> : "—"}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
      </TabsContent>
    </Tabs>
  );
}

export default function PromptEditorPage() {
  const { id } = useParams();
  const isNew = !id || id === "new";
  const nav = useNavigate();
  const qc = useQueryClient();
  const detail = useAdminPrompt(isNew ? undefined : id);
  const meta = useAdminPrompts({ page_size: 1 });
  const caps = useCapabilities();
  const [f, setF] = React.useState<Form>(EMPTY);
  const [errors, setErrors] = React.useState<string[]>([]);
  const [busy, setBusy] = React.useState(false);
  React.useEffect(() => {
    if (detail.data) setF(fromPrompt(detail.data));
  }, [detail.data?.id, detail.data?.version, detail.data?.status, detail.data?.is_featured, detail.data?.featured_order]);

  const ident = meta.data?.identity;
  const facets = meta.data?.facets;
  const d = detail.data;
  const isAdmin = ident?.role === "admin";
  const canEdit = !!ident?.can_author && (isNew || isAdmin || (d?.status === "draft" && [d?.owner, d?.created_by].includes(ident?.user)));
  const domainLabel = facets?.domains.find((x) => x.key === f.domain)?.label ?? f.domain;
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setF((s) => ({ ...s, [k]: v }));

  async function call<T>(fn: () => Promise<T>, ok: string, after?: (r: T) => void) {
    setBusy(true);
    setErrors([]);
    try {
      const r = await fn();
      toast.success(ok);
      qc.invalidateQueries({ queryKey: ["admin-prompts"] });
      qc.invalidateQueries({ queryKey: ["prompts"] });
      after?.(r);
    } catch (e: any) {
      setErrors(errorList(e));
      toast.error(e?.message ?? "Request failed");
    } finally {
      setBusy(false);
    }
  }

  const body = () => {
    const b: Record<string, unknown> = { ...f, default_time_window: f.default_time_window || null, icon: f.icon || null };
    if (!isAdmin) {
      delete b.owner;
      delete b.is_featured;
      delete b.featured_order;
    }
    return b;
  };
  const save = () =>
    isNew
      ? call(() => api.post<PromptDetail>("/api/admin/prompts", body()), "Draft prompt created", (r) => nav(`/admin/prompts/${r.id}`, { replace: true }))
      : call(() => api.put<PromptDetail>(`/api/admin/prompts/${id}`, body()), "Prompt saved");
  const action = (a: string, label: string) => call(() => api.post(`/api/admin/prompts/${id}/${a}`), label);

  if (!isNew && detail.isLoading) return <PageBody><Loading rows={8} /></PageBody>;
  if (!isNew && detail.error) return <PageBody><ErrorState error={detail.error} retry={detail.refetch} /></PageBody>;
  const Icon = promptIcon(f.icon);

  return (
    <>
      <PageHeader
        icon={<MessageSquareText className="size-4" />}
        title={isNew ? "New prompt" : d?.title ?? "Prompt"}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/admin/prompts" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Prompt Management</Link>
            {d && (
              <>
                <StatusBadge status={d.status} />
                {d.approval_status === "pending" && <Badge variant="violet">awaiting review</Badge>}
                {d.approval_status === "rejected" && <Badge variant="red">changes requested</Badge>}
                {!d.is_active && <Badge variant="secondary">inactive</Badge>}
                <span>v{d.version} · owner {d.owner || "—"} · updated {formatDateTime(d.updated_at)} by {d.updated_by}</span>
                <span>· {d.usage_count ?? 0} uses · {d.favorite_count ?? 0} bookmarks</span>
              </>
            )}
          </span>
        }
        actions={
          <>
            <IdentityPicker />
            {d && ident?.role === "sme" && d.status === "draft" && d.approval_status !== "pending" && canEdit && (
              <Button variant="outline" disabled={busy} onClick={() => action("submit", "Submitted for publication")}><Send /> Submit for publication</Button>
            )}
            {d && ident?.can_publish && d.status === "draft" && d.approval_status === "pending" && (
              <Button variant="outline" disabled={busy} onClick={() => call(() => api.post(`/api/admin/prompts/${id}/reject`, { note: "" }), "Sent back to the author")}><Undo2 /> Request changes</Button>
            )}
            {d && ident?.can_publish && d.status === "draft" && <Button disabled={busy} onClick={() => action("publish", "Published")}><Rocket /> Publish</Button>}
            {d && ident?.can_publish && d.status === "published" && <Button variant="outline" disabled={busy} onClick={() => action("unpublish", "Unpublished: back to draft")}><EyeOff /> Unpublish</Button>}
            {d && ident?.can_publish && d.status !== "archived" && <Button variant="outline" disabled={busy} onClick={() => action("archive", "Archived")}><Archive /> Archive</Button>}
            {d && ident?.can_publish && d.status === "archived" && <Button variant="outline" disabled={busy} onClick={() => action("reactivate", "Reactivated as a draft")}><RotateCcw /> Reactivate</Button>}
            {d && canEdit && d.status === "draft" && !d.published_at && !d.usage_count && (
              <Button variant="ghost" disabled={busy} onClick={() => call(() => api.del(`/api/admin/prompts/${id}`), "Draft deleted", () => nav("/admin/prompts"))} aria-label="Delete draft"><Trash2 /></Button>
            )}
          </>
        }
      />
      <PageBody>
        {errors.length > 0 && (
          <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-[13px] text-red-800" role="alert">
            <ul className="list-disc pl-4">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
          </div>
        )}
        {!canEdit && ident && (
          <div className="rounded-md border bg-amber-50 px-3 py-2 text-[12.5px] text-amber-900">
            {ident.can_author ? "An sme can edit only its own drafts. Ask an admin to unpublish this prompt first." : `Role '${ident.role}' can view prompts but not edit them.`}
          </div>
        )}
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
          <div className="space-y-4">
            <Card>
              <CardHeader><CardTitle>Prompt</CardTitle></CardHeader>
              <CardContent className="grid gap-3 sm:grid-cols-2">
                <Field label="Title" className="sm:col-span-2"><Input value={f.title} disabled={!canEdit} onChange={(e) => set("title", e.target.value)} maxLength={200} /></Field>
                <Field label="Prompt text" hint="Exactly what is sent to the agent. Use {{variable}} for inputs." className="sm:col-span-2">
                  <Textarea rows={3} value={f.text} disabled={!canEdit} onChange={(e) => set("text", e.target.value)} maxLength={4000} />
                </Field>
                <Field label="Short description" className="sm:col-span-2"><Textarea rows={2} value={f.description} disabled={!canEdit} onChange={(e) => set("description", e.target.value)} /></Field>
                <Field label="Domain">
                  <NativeSelect value={f.domain} disabled={!canEdit} onChange={(e) => set("domain", e.target.value)}>
                    {(facets?.domains ?? [{ key: "cross_domain", label: "Cross-Domain Intelligence" }]).map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
                  </NativeSelect>
                </Field>
                <Field label="Category">
                  <Input list="prompt-categories" value={f.category} disabled={!canEdit} onChange={(e) => set("category", e.target.value)} />
                  <datalist id="prompt-categories">{facets?.categories.map((c) => <option key={c} value={c} />)}</datalist>
                </Field>
                <Field label="Tags (comma separated)"><ListInput value={f.tags} onChange={(v) => set("tags", v)} /></Field>
                <Field label="Icon">
                  <div className="flex items-center gap-2">
                    <span className="grid size-8 shrink-0 place-items-center rounded-md border bg-white text-blue-600"><Icon className="size-4" /></span>
                    <NativeSelect value={f.icon} disabled={!canEdit} onChange={(e) => set("icon", e.target.value)}>
                      {Object.keys(PROMPT_ICONS).map((k) => <option key={k} value={k}>{k}</option>)}
                    </NativeSelect>
                  </div>
                </Field>
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Execution intent</CardTitle></CardHeader>
              <CardContent className="grid gap-3 sm:grid-cols-2">
                <Field label="Suggested execution type" hint="A hint for reviewers; the agent classifies every request itself">
                  <NativeSelect value={f.execution_type} disabled={!canEdit} onChange={(e) => set("execution_type", e.target.value)}>
                    {Object.entries(EXECUTION_TYPE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </NativeSelect>
                </Field>
                <Field label="Default time window" hint="Optional, e.g. 90d, 12w, 6m, 1y: sets the analysis lookback">
                  <Input value={f.default_time_window} disabled={!canEdit} onChange={(e) => set("default_time_window", e.target.value)} placeholder="none" />
                </Field>
                <Field label="Related capabilities" hint="Optional references into the Analytical Catalog" className="sm:col-span-2">
                  <ListInput value={f.capability_ids} onChange={(v) => set("capability_ids", v.map((x) => x.toUpperCase()))} placeholder={(caps.data ?? []).slice(0, 3).map((c) => c.id).join(", ")} />
                </Field>
                <Field label="Expected outcome" className="sm:col-span-2"><Textarea rows={2} value={f.expected_outcome} disabled={!canEdit} onChange={(e) => set("expected_outcome", e.target.value)} /></Field>
                <div className="sm:col-span-2">
                  <div className="mb-1 text-[12px] font-medium text-slate-700">Input variables</div>
                  <VariablesEditor value={f.variables} onChange={(v) => set("variables", v)} text={f.text} />
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Visibility and featuring</CardTitle></CardHeader>
              <CardContent className="grid gap-3 sm:grid-cols-2">
                <Field label="Visible to">
                  <NativeSelect value={f.visibility} disabled={!canEdit} onChange={(e) => set("visibility", e.target.value as Form["visibility"])}>
                    <option value="organization">Everyone in the organization</option>
                    <option value="roles">Only selected roles</option>
                  </NativeSelect>
                </Field>
                {f.visibility === "roles" ? (
                  <div>
                    <div className="mb-1 text-[12px] font-medium text-slate-700">Audience roles</div>
                    <div className="flex flex-wrap gap-2">
                      {ROLES.map((r) => (
                        <label key={r} className="flex items-center gap-1 text-xs">
                          <input type="checkbox" disabled={!canEdit} checked={f.audience_roles.includes(r)}
                                 onChange={(e) => set("audience_roles", e.target.checked ? [...f.audience_roles, r] : f.audience_roles.filter((x) => x !== r))} /> {r}
                        </label>
                      ))}
                    </div>
                  </div>
                ) : <div />}
                {isAdmin && (
                  <>
                    <Field label="Owner"><Input value={f.owner} onChange={(e) => set("owner", e.target.value)} placeholder="defaults to you" /></Field>
                    <div className="flex items-end gap-3">
                      <label className="flex items-center gap-2 pb-1.5 text-[13px]"><Switch checked={f.is_featured} onCheckedChange={(c) => set("is_featured", c)} aria-label="Featured" /> Featured on the landing page</label>
                      {f.is_featured && <Field label="Order"><Input type="number" min={0} className="w-20" value={f.featured_order} onChange={(e) => set("featured_order", Number(e.target.value))} /></Field>}
                    </div>
                  </>
                )}
              </CardContent>
            </Card>
            {canEdit && (
              <div className="flex items-center gap-2">
                {!isNew && <Input className="max-w-md" placeholder="Change note (optional)" value={f.change_note} onChange={(e) => set("change_note", e.target.value)} />}
                <Button disabled={busy || !f.title || !f.text} onClick={save}><Save /> {isNew ? "Create draft" : "Save changes"}</Button>
                {!isNew && d?.status === "published" && <span className="text-[11px] text-muted-foreground">Saving a published prompt creates v{(d?.version ?? 0) + 1} and is live immediately.</span>}
              </div>
            )}
            {d && <DetailTabs d={d} />}
          </div>
          <div className="space-y-4">
            <Preview f={f} domainLabel={domainLabel} />
          </div>
        </div>
      </PageBody>
    </>
  );
}
