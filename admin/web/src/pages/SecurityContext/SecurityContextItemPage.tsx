/* One security context definition: a structured editor for the draft, the approval lifecycle (submit, approve,
   reject, publish, retire, restore), versions with diffs, validation, a test against the data and the audit trail. */
import * as React from "react";
import { Link, useParams } from "react-router-dom";
import { AlertTriangle, ArrowLeft, Archive, BookMarked, Check, CheckCircle2, FilePlus2, FlaskConical, Rocket, RotateCcw, Save, Send, ShieldCheck, X } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { useRegistryItem } from "@shared/hooks/studio";
import type { StudioItem } from "@shared/types";
import { Badge, Button, Card, InfoTip, CardContent, CardHeader, CardTitle, Field, Input, NativeSelect, Switch, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@shared/components/ui";
import { DataTable, ErrorState, KeyValue, Loading, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { formatDateTime } from "@shared/lib/utils";
import { IdentityPicker } from "@/pages/Studio/IdentityPicker";
import { JsonEditor } from "@/pages/Studio/RegistryListPage";
import { ConditionBuilder } from "./ConditionBuilder";
import { type ContextMeta, type Group, KIND, lines, useContextMeta } from "./model";

const LIFECYCLE = ["draft", "in_review", "approved", "published", "retired"];

function Lifecycle({ status }: { status: string }) {
  const idx = LIFECYCLE.indexOf(status);
  return (
    <div className="flex flex-wrap items-center gap-1 text-[11px]" data-testid="lifecycle">
      {LIFECYCLE.map((s, i) => (
        <React.Fragment key={s}>
          <span className={`rounded-full px-2 py-0.5 ${i <= idx ? (s === "retired" ? "bg-slate-500 text-white" : "bg-violet-600 text-white") : "bg-slate-100 text-slate-500"}`}>{s.replace("_", " ")}</span>
          {i < LIFECYCLE.length - 1 && <span className="text-slate-300">→</span>}
        </React.Fragment>
      ))}
      {idx < 0 && <StatusBadge status={status} className="ml-2" />}
    </div>
  );
}

interface Draft {
  name: string; description: string; owner: string; change_note: string; domain: string;
  effective_from: string; effective_to: string; spec: Record<string, any>;
}
const toDraft = (v: StudioItem): Draft => ({
  name: v.name, description: v.description, owner: v.owner, change_note: v.change_note, domain: v.domain ?? "",
  effective_from: v.effective_from ?? "", effective_to: v.effective_to ?? "", spec: JSON.parse(JSON.stringify(v.spec ?? {})),
});

function SpecEditor({ d, setSpec, meta, editable }: { d: Draft; setSpec: (patch: Record<string, any>) => void; meta: ContextMeta; editable: boolean }) {
  const s = d.spec;
  const cat = s.category ?? "security_definition";
  const entity = s.applies_to?.entity ?? "";
  const ent = meta.entities.find((e) => e.key === entity);
  const hasConditions = !!s.conditions;
  const effects = meta.effects;
  return (
    <div className="space-y-3">
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Category" hint={meta.categories.find((c) => c.key === cat)?.help}>
          <NativeSelect value={cat} disabled={!editable} onChange={(e) => setSpec({ category: e.target.value })}>
            {meta.categories.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
          </NativeSelect>
        </Field>
        <Field label="Applicable entity" hint="what the definition classifies or is about">
          <NativeSelect value={entity} disabled={!editable} onChange={(e) => setSpec({ applies_to: { ...(s.applies_to ?? {}), entity: e.target.value || undefined } })}>
            <option value="">— none —</option>
            {meta.entities.map((e) => <option key={e.key} value={e.key}>{e.name}</option>)}
          </NativeSelect>
        </Field>
        <Field label="Related entities" hint="comma separated">
          <Input value={(s.applies_to?.related ?? []).join(", ")} disabled={!editable} list="ctx-related"
            onChange={(e) => setSpec({ applies_to: { ...(s.applies_to ?? {}), related: lines(e.target.value) } })} />
          <datalist id="ctx-related">{(ent?.related ?? []).map((r) => <option key={r} value={r} />)}</datalist>
        </Field>
      </div>
      <Field label={cat === "interpretation_guidance" ? "Guidance" : "Definition"} hint="plain language; the agent quotes it, and SMEs approve it">
        <Textarea rows={4} value={s.definition ?? ""} disabled={!editable} onChange={(e) => setSpec({ definition: e.target.value })} />
      </Field>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Classification it establishes" hint="label used by other definitions, e.g. critical_application">
          <Input className="font-mono" value={s.classification?.label ?? ""} disabled={!editable}
            onChange={(e) => setSpec({ classification: e.target.value ? { ...(s.classification ?? {}), label: e.target.value } : undefined })} />
        </Field>
        <Field label="Classification term" hint="shown to analysts">
          <Input value={s.classification?.term ?? ""} disabled={!editable || !s.classification?.label}
            onChange={(e) => setSpec({ classification: { ...(s.classification ?? {}), term: e.target.value } })} />
        </Field>
        <Field label="Scope: also applies in domains" hint="comma separated; leave empty for its own domain">
          <Input value={(s.scope?.domains ?? []).join(", ")} disabled={!editable} onChange={(e) => setSpec({ scope: { ...(s.scope ?? {}), domains: lines(e.target.value) } })} />
        </Field>
      </div>
      <div>
        <div className="mb-1 flex items-center gap-2">
          <span className="text-xs font-medium text-slate-700">Structured conditions</span>
          <InfoTip label="Structured conditions" content="Deterministic rules the agent evaluates on the data to classify records or apply the effect. Attributes the data does not have are reported as missing data, never assumed. Turn off for text-only definitions." />
          {editable && (
            <label className="flex items-center gap-1.5 text-[11px] text-slate-500">
              <Switch checked={hasConditions} onCheckedChange={(on) => setSpec({ conditions: on ? { match: "all", rules: [] } : undefined })} /> evaluate on the data
            </label>
          )}
        </div>
        {hasConditions ? (
          <ConditionBuilder value={s.conditions as Group} onChange={(g) => setSpec({ conditions: g })} entity={entity || undefined} meta={meta} disabled={!editable} />
        ) : (
          <p className="text-[11px] text-slate-500">None: the agent uses the text as guidance{s.references?.length ? " and the conditions of the definitions it references" : ""}.</p>
        )}
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Effect" hint={effects.find((x) => x.key === s.effect?.action)?.label}>
          <NativeSelect value={s.effect?.action ?? ""} disabled={!editable} onChange={(e) => setSpec({ effect: e.target.value ? { ...(s.effect ?? {}), action: e.target.value } : undefined })}>
            <option value="">— none (definition or criteria) —</option>
            {effects.map((x) => <option key={x.key} value={x.key}>{x.key.replace(/_/g, " ")}</option>)}
          </NativeSelect>
        </Field>
        {s.effect?.action === "elevate_priority" && (
          <Field label="Priority points" hint="added to the ranking score (max 30); severity is never changed">
            <Input type="number" min={1} max={30} value={s.effect?.points ?? 10} disabled={!editable} onChange={(e) => setSpec({ effect: { ...s.effect, points: Number(e.target.value) } })} />
          </Field>
        )}
        <Field label="References" hint="keys of definitions it builds on">
          <Input className="font-mono text-xs" value={(s.references ?? []).join(", ")} disabled={!editable} onChange={(e) => setSpec({ references: lines(e.target.value) })} />
        </Field>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Keywords" hint="words in a question that make it relevant" className="md:col-span-2">
          <Input value={(s.keywords ?? []).join(", ")} disabled={!editable} onChange={(e) => setSpec({ keywords: lines(e.target.value) })} />
        </Field>
        <Field label="Source" hint="policy, standard or SME workshop">
          <Input value={s.source ?? ""} disabled={!editable} onChange={(e) => setSpec({ source: e.target.value })} />
        </Field>
      </div>
      <label className="flex items-center gap-2 text-xs text-slate-600">
        <Switch checked={!!s.sample} disabled={!editable} onCheckedChange={(on) => setSpec({ sample: on || undefined })} />
        Sample content (illustrative, not enterprise policy). Answers that use it say so.
        <InfoTip label="Sample content" content="Mark illustrative definitions that are not your organisation's policy. They can still be published for testing, and every answer that uses one says it is sample content." />
      </label>
    </div>
  );
}

function TestResult({ test }: { test: StudioItem["last_test"] }) {
  if (!test?.at) return <p className="text-xs text-muted-foreground">Not tested yet.</p>;
  const o = test.output ?? {};
  return (
    <div className="space-y-2 text-xs" data-testid="context-test">
      <div className="flex items-center gap-2">
        {test.ok ? <CheckCircle2 className="size-4 text-green-600" /> : <X className="size-4 text-red-600" />}
        <span className="font-medium">{test.summary}</span>
        <span className="text-slate-400">{formatDateTime(test.at)} · data as of {o.as_of}</span>
      </div>
      {o.counts && (
        <div className="flex flex-wrap gap-2">
          <Badge variant="green">meets: {o.counts.true}</Badge>
          <Badge variant="secondary">does not: {o.counts.false}</Badge>
          <Badge variant="amber">not determined: {o.counts.unknown}</Badge>
          {!!o.potential && <Badge variant="violet">potential: {o.potential}</Badge>}
        </div>
      )}
      {o.unavailable?.length > 0 && (
        <div className="rounded border border-amber-200 bg-amber-50 px-2 py-1 text-amber-900">
          <AlertTriangle className="mr-1 inline size-3.5" /> Missing data, reported rather than assumed: {o.unavailable.join("; ")}
        </div>
      )}
      {o.retrieval && <p className="text-slate-600">For the test question the agent would {o.retrieval.selected ? `select it (${o.retrieval.why.join("; ")})` : "not select it"}.</p>}
      {o.rules?.length > 0 && <DataTable columns={["rule", "evaluable", "true"]} rows={o.rules.map((r: any) => ({ ...r, evaluable: r.evaluable ? "yes" : "no", true: r.true ?? "—" }))} />}
      {o.matches?.length > 0 && <DataTable columns={["name", "id", "because"]} rows={o.matches} maxRows={25} />}
    </div>
  );
}

export default function SecurityContextItemPage() {
  const { key = "" } = useParams();
  const q = useRegistryItem(KIND, key);
  const meta = useContextMeta();
  const [sel, setSel] = React.useState<number | null>(null);
  const [draft, setDraft] = React.useState<Draft | null>(null);
  const [json, setJson] = React.useState("");
  const [question, setQuestion] = React.useState("Identify the 10 most concerning applications based on vulnerability exposure.");
  const [note, setNote] = React.useState("");
  const [diffWith, setDiffWith] = React.useState<number | null>(null);
  const [diff, setDiff] = React.useState<any[] | null>(null);
  const d = q.data;
  const v: StudioItem | undefined = d ? (d.versions.find((x) => x.version === sel) ?? d.latest) : undefined;
  React.useEffect(() => {
    if (v) { setDraft(toDraft(v)); setJson(JSON.stringify(v.spec ?? {}, null, 2)); }
  }, [v?.id, v?.updated_at]);

  const base = `/api/studio/${KIND}/${encodeURIComponent(key)}`;
  const vb = v ? `${base}/versions/${v.version}` : "";
  const inv = { invalidate: [["studio"]] };
  const payload = () => ({ ...draft!, domain: draft!.domain || null, effective_from: draft!.effective_from || null, effective_to: draft!.effective_to || null });
  const save = useApiMutation(() => api.put(vb, payload()), { ...inv, success: "Draft saved" });
  const validate = useApiMutation(() => api.post<any>(`${vb}/validate`), { ...inv, success: (r) => (r.ok ? "Validation passed" : `Validation failed: ${r.errors.join("; ")}`) });
  const test = useApiMutation(() => api.post<any>(`${vb}/test`, { params: { question, limit: 15 } }), { ...inv, success: (r) => `Test ${r.ok ? "ran" : "failed"}: ${r.summary}` });
  const act = useApiMutation((a: string) => api.post<StudioItem>(`${vb}/${a}`, { note }), { ...inv, success: (r) => `v${r.version} is now ${r.status.replace("_", " ")}` });
  const newDraft = useApiMutation(() => api.post<StudioItem>(`${base}/draft`, { note: "" }), { ...inv, success: (r) => `Draft v${r.version} created`, onSuccess: (r) => setSel(r.version) });
  const retire = useApiMutation(() => api.post<StudioItem>(`${base}/retire`, { note }), { ...inv, success: "Retired: agents no longer use this definition" });

  async function loadDiff(other: number) {
    setDiffWith(other);
    const r = await api.get<{ changes: any[] }>(`${base}/diff?a=${other}&b=${v!.version}`);
    setDiff(r.changes);
  }

  if (q.isLoading || meta.isLoading) return <PageBody><Loading rows={6} /></PageBody>;
  if (q.error || meta.error || !d || !v || !draft || !meta.data) return <PageBody><ErrorState error={q.error ?? meta.error ?? "Not found"} /></PageBody>;
  const editable = ["draft", "rejected"].includes(v.status);
  const open = d.versions.find((x) => ["draft", "rejected", "in_review", "approved"].includes(x.status));
  const setSpec = (patch: Record<string, any>) => {
    const spec = { ...draft.spec, ...patch };
    Object.keys(patch).forEach((k) => patch[k] === undefined && delete spec[k]);
    setDraft({ ...draft, spec });
    setJson(JSON.stringify(spec, null, 2));
  };
  const catLabel = meta.data.categories.find((c) => c.key === v.spec?.category)?.label;

  return (
    <>
      <PageHeader
        icon={<BookMarked className="size-4" />}
        title={d.latest.name}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/admin/security-context" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Security Context Management</Link>
            <span className="font-mono text-[11px]">{key}</span>
            {catLabel && <Badge variant="secondary">{catLabel}</Badge>}
            {d.published ? <Badge variant="green">used by agents: v{d.published.version}</Badge> : <Badge variant="amber">not used by agents</Badge>}
            {d.latest.domain && <Badge variant="outline">{d.latest.domain}</Badge>}
            {v.spec?.sample && <Badge variant="amber">sample, pending SME approval</Badge>}
          </span>
        }
        actions={<IdentityPicker />}
      />
      <PageBody className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-slate-500">Version</span>
          {d.versions.map((x) => (
            <button key={x.version} onClick={() => { setSel(x.version); setDiff(null); }} className={`rounded-md border px-2 py-1 text-xs ${x.version === v.version ? "border-violet-400 bg-violet-50" : "hover:bg-slate-50"}`}>
              v{x.version} <span className="text-slate-500">{x.status.replace("_", " ")}</span>
            </button>
          ))}
          {!open && d.published && <Button size="sm" variant="outline" onClick={() => newDraft.mutate(undefined)}><FilePlus2 /> New draft from live</Button>}
        </div>

        <Card>
          <CardHeader>
            <div className="space-y-1">
              <CardTitle>v{v.version} · {v.name}</CardTitle>
              <Lifecycle status={v.status} />
            </div>
            <div className="flex flex-wrap gap-1.5">
              {editable && <Button size="sm" variant="outline" onClick={() => save.mutate(undefined)} disabled={save.isPending}><Save /> Save</Button>}
              <Button size="sm" variant="outline" onClick={() => validate.mutate(undefined)} disabled={validate.isPending}><ShieldCheck /> Validate</Button>
              <Button size="sm" variant="outline" onClick={() => test.mutate(undefined)} disabled={test.isPending}><FlaskConical /> Test on data</Button>
              {editable && <Button size="sm" onClick={() => act.mutate("submit")} disabled={!v.validation?.ok}><Send /> Submit for approval</Button>}
              {v.status === "in_review" && <Button size="sm" onClick={() => act.mutate("approve")}><Check /> Approve</Button>}
              {["in_review", "approved"].includes(v.status) && <Button size="sm" variant="outline" className="text-red-600" onClick={() => act.mutate("reject")}><X /> Reject</Button>}
              {v.status === "approved" && <Button size="sm" onClick={() => act.mutate("publish")}><Rocket /> Publish</Button>}
              {["superseded", "inactive", "retired"].includes(v.status) && (
                <Button size="sm" variant="outline" onClick={() => window.confirm(`Restore v${v.version}? It returns to approved and needs publishing.`) && act.mutate("restore")}><RotateCcw /> Restore</Button>
              )}
              {v.status === "published" && (
                <Button size="sm" variant="outline" className="text-red-600" onClick={() => window.confirm("Retire this definition? Agents stop using it; it stays in the history.") && retire.mutate(undefined)}><Archive /> Retire</Button>
              )}
            </div>
          </CardHeader>
          <CardContent>
            {v.status === "in_review" && v.spec?.sample && (
              <div className="mb-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                Sample content awaiting SME review. Approve and publish only if your organisation adopts this definition; agents ignore it until then.
              </div>
            )}
            <Tabs defaultValue="definition">
              <TabsList>
                <TabsTrigger value="definition">Definition</TabsTrigger>
                <TabsTrigger value="json">JSON</TabsTrigger>
                <TabsTrigger value="validation">Validation {v.validation?.at ? (v.validation.ok ? "✓" : "✗") : ""}</TabsTrigger>
                <TabsTrigger value="test">Test {v.last_test?.at ? (v.last_test.ok ? "✓" : "✗") : ""}</TabsTrigger>
                <TabsTrigger value="history">Versions & audit</TabsTrigger>
              </TabsList>
              <TabsContent value="definition" className="space-y-4">
                {!editable && <p className="text-xs text-slate-500">This version is {v.status.replace("_", " ")} and read-only. Create a new draft to change it.</p>}
                <div className="grid gap-3 md:grid-cols-4">
                  <Field label="Name" className="md:col-span-2"><Input value={draft.name} disabled={!editable} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></Field>
                  <Field label="Security domain">
                    <NativeSelect value={draft.domain} disabled={!editable} onChange={(e) => setDraft({ ...draft, domain: e.target.value })}>
                      <option value="">All domains</option>
                      {meta.data.domains.map((x) => <option key={x.key} value={x.key}>{x.name}</option>)}
                    </NativeSelect>
                  </Field>
                  <Field label="SME owner"><Input value={draft.owner} disabled={!editable} onChange={(e) => setDraft({ ...draft, owner: e.target.value })} /></Field>
                  <Field label="Description" className="md:col-span-2"><Textarea rows={2} value={draft.description} disabled={!editable} onChange={(e) => setDraft({ ...draft, description: e.target.value })} /></Field>
                  <Field label="Effective from"><Input type="date" value={draft.effective_from} disabled={!editable} onChange={(e) => setDraft({ ...draft, effective_from: e.target.value })} /></Field>
                  <Field label="Effective to"><Input type="date" value={draft.effective_to} disabled={!editable} onChange={(e) => setDraft({ ...draft, effective_to: e.target.value })} /></Field>
                  <Field label="Change note" className="md:col-span-4"><Input value={draft.change_note} disabled={!editable} onChange={(e) => setDraft({ ...draft, change_note: e.target.value })} /></Field>
                </div>
                <SpecEditor d={draft} setSpec={setSpec} meta={meta.data} editable={editable} />
              </TabsContent>
              <TabsContent value="json" className="space-y-2">
                <p className="text-xs text-slate-600">The same definition as JSON, for bulk edits. Changes here replace the structured fields.</p>
                {editable ? (
                  <JsonEditor rows={24} value={json} onChange={(s) => { setJson(s); try { setDraft({ ...draft, spec: JSON.parse(s) }); } catch { /* keep editing */ } }} />
                ) : (
                  <pre className="max-h-[480px] overflow-auto rounded-md bg-slate-50 p-3 font-mono text-[11.5px] text-slate-700">{json}</pre>
                )}
              </TabsContent>
              <TabsContent value="validation" className="space-y-2 text-xs">
                {!v.validation?.at ? <p className="text-muted-foreground">Not validated yet.</p> : (
                  <>
                    <div className="flex items-center gap-2">{v.validation.ok ? <CheckCircle2 className="size-4 text-green-600" /> : <X className="size-4 text-red-600" />} {v.validation.ok ? "Valid" : "Invalid"} · {formatDateTime(v.validation.at)}</div>
                    {(v.validation.errors ?? []).map((e) => <div key={e} className="rounded border border-red-200 bg-red-50 px-2 py-1 text-red-800">{e}</div>)}
                    {(v.validation.warnings ?? []).map((e) => <div key={e} className="rounded border border-amber-200 bg-amber-50 px-2 py-1 text-amber-900">{e}</div>)}
                  </>
                )}
              </TabsContent>
              <TabsContent value="test" className="space-y-3">
                <p className="text-xs text-slate-600">Evaluates this version on the current data (other classifications come from published definitions) and checks whether the agent would select it for the question. Tests never change what agents use.</p>
                <Field label="Test question"><Input value={question} onChange={(e) => setQuestion(e.target.value)} /></Field>
                <TestResult test={v.last_test} />
              </TabsContent>
              <TabsContent value="history" className="space-y-3">
                <KeyValue items={[
                  ["Created by", v.created_by], ["Created", formatDateTime(v.created_at)], ["Approved by", v.approved_by ?? "—"],
                  ["Published", formatDateTime(v.published_at)], ["Retired", v.retired_at ? `${formatDateTime(v.retired_at)} by ${v.retired_by}` : "—"],
                ]} />
                {d.versions.length > 1 && (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-1 text-xs">
                      <span className="text-slate-500">Compare v{v.version} with</span>
                      {d.versions.filter((x) => x.version !== v.version).map((x) => (
                        <button key={x.version} onClick={() => loadDiff(x.version)} className={`rounded border px-1.5 py-0.5 ${diffWith === x.version ? "border-violet-400 bg-violet-50" : ""}`}>v{x.version}</button>
                      ))}
                    </div>
                    {diff && (diff.length ? <DataTable columns={["field", "before", "after"]} rows={diff.map((c) => ({ field: c.field, before: JSON.stringify(c.before), after: JSON.stringify(c.after) }))} /> : <p className="text-xs text-slate-500">No differences.</p>)}
                  </div>
                )}
                <Field label="Review note (sent with approve, reject and retire)"><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
                <DataTable columns={["at", "action", "version", "actor", "role", "details"]}
                  rows={d.audit.map((e) => ({ ...e, at: formatDateTime(e.at), details: Object.keys(e.details ?? {}).length ? JSON.stringify(e.details) : "" }))} maxRows={50} />
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>
      </PageBody>
    </>
  );
}
