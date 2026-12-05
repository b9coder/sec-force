import * as React from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Ban, Check, CheckCircle2, FilePlus2, FlaskConical, RotateCcw, Rocket, Save, Send, ShieldCheck, X } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { useRegistryItem } from "@shared/hooks/studio";
import type { StudioItem } from "@shared/types";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Field, Input, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@shared/components/ui";
import { DataTable, ErrorState, KeyValue, Loading, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { formatDateTime } from "@shared/lib/utils";
import { KIND_MAP } from "./kinds";
import { IdentityPicker } from "./IdentityPicker";
import { JsonEditor } from "./RegistryListPage";
import { GlossaryForm } from "./GlossaryForm";
import { MetricRetrievalForm } from "./MetricRetrievalForm";

const LIFECYCLE = ["draft", "in_review", "approved", "published"];

function Lifecycle({ status }: { status: string }) {
  const idx = LIFECYCLE.indexOf(status);
  return (
    <div className="flex items-center gap-1 text-[11px]">
      {LIFECYCLE.map((s, i) => (
        <React.Fragment key={s}>
          <span className={`rounded-full px-2 py-0.5 ${i <= idx ? "bg-violet-600 text-white" : "bg-slate-100 text-slate-500"}`}>{s.replace("_", " ")}</span>
          {i < LIFECYCLE.length - 1 && <span className="text-slate-300">→</span>}
        </React.Fragment>
      ))}
      {idx < 0 && <StatusBadge status={status} className="ml-2" />}
    </div>
  );
}

function TestOutput({ test }: { test: StudioItem["last_test"] }) {
  if (!test?.at) return <p className="text-xs text-muted-foreground">Not tested yet.</p>;
  const out = test.output ?? {};
  return (
    <div className="space-y-2 text-xs">
      <div className="flex items-center gap-2">
        {test.ok ? <CheckCircle2 className="size-4 text-green-600" /> : <X className="size-4 text-red-600" />}
        <span className="font-medium">{test.summary}</span>
        <span className="text-slate-400">{formatDateTime(test.at)}</span>
      </div>
      {out.output && (
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-slate-600">
          <span>Output: <b>{out.output}</b></span>
          {out.value !== undefined && out.output === "value" && <span>Value: <b>{String(out.value)}</b>{out.metric?.unit ? ` ${out.metric.unit}` : ""} (n={out.sample_size ?? "?"})</span>}
          {out.pagination && <span>Page {out.pagination.page} of {out.pagination.pages ?? "?"} · {out.pagination.total ?? "?"} records{out.pagination.has_more ? " · more available" : ""}</span>}
          {out.time_window && <span>Window: {String(out.time_window.start ?? "").slice(0, 10)} to {String(out.time_window.end ?? "").slice(0, 10)}</span>}
          {out.source?.type && <span>Source: {out.source.type}{out.source.request && out.source.type !== "sql" ? ` · ${out.source.request}` : ""}</span>}
        </div>
      )}
      {test.comparison?.rows && (
        <div>
          <div className="mb-1 font-semibold text-slate-700">Compared with published v{test.comparison.published_version}</div>
          <DataTable columns={["dimension", "published", "draft", "delta"]} rows={test.comparison.rows} maxRows={30} />
        </div>
      )}
      {Array.isArray(out.rows) && out.rows.length > 0 && (
        <DataTable columns={out.columns ?? Object.keys(out.rows[0])} rows={out.rows} maxRows={25} />
      )}
      {out.examples && <DataTable columns={["text", "matched"]} rows={out.examples.map((e: any) => ({ text: e.text, matched: e.matched.join(", ") }))} />}
      {out.checks && <DataTable columns={["check", "passed", "expected", "actual"]} rows={out.checks.map((c: any) => ({ ...c, passed: c.passed ? "yes" : "no", expected: JSON.stringify(c.expected), actual: JSON.stringify(c.actual) }))} />}
      {out.sql && <pre className="max-h-48 overflow-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-100">{out.sql}</pre>}
      {!out.rows && !out.examples && !out.checks && Object.keys(out).length > 0 && (
        <pre className="max-h-72 overflow-auto rounded bg-slate-50 p-2 font-mono text-[11px] text-slate-700">{JSON.stringify(out, null, 2)}</pre>
      )}
    </div>
  );
}

export default function RegistryItemPage() {
  const { kind = "", key = "" } = useParams();
  const meta = KIND_MAP[kind];
  const q = useRegistryItem(kind, key);
  const [sel, setSel] = React.useState<number | null>(null);
  const [draft, setDraft] = React.useState({ name: "", description: "", owner: "", change_note: "", spec: "" });
  const [testParams, setTestParams] = React.useState("");
  const [note, setNote] = React.useState("");
  const [diffWith, setDiffWith] = React.useState<number | null>(null);
  const [diff, setDiff] = React.useState<any[] | null>(null);
  const [asJson, setAsJson] = React.useState(false);
  const d = q.data;
  const v: StudioItem | undefined = d ? (d.versions.find((x) => x.version === sel) ?? d.latest) : undefined;
  React.useEffect(() => {
    if (v) setDraft({ name: v.name, description: v.description, owner: v.owner, change_note: v.change_note, spec: JSON.stringify(v.spec ?? {}, null, 2) });
  }, [v?.id, v?.updated_at]);
  React.useEffect(() => setTestParams(JSON.stringify(meta?.testParams ?? {}, null, 2)), [kind]);

  const base = `/api/studio/${kind}/${encodeURIComponent(key)}`;
  const vb = v ? `${base}/versions/${v.version}` : "";
  const inv = { invalidate: [["studio"], ["capabilities"], ["capability"], ["playbooks"], ["playbook"]] };
  const save = useApiMutation(() => api.put(vb, { ...draft, spec: JSON.parse(draft.spec || "{}") }), { ...inv, success: "Draft saved" });
  const validate = useApiMutation(() => api.post<any>(`${vb}/validate`), { ...inv, success: (r) => (r.ok ? "Validation passed" : `Validation failed: ${r.errors.join("; ")}`) });
  const test = useApiMutation(() => api.post<any>(`${vb}/test`, { params: JSON.parse(testParams || "{}") }), { ...inv, success: (r) => `Test ${r.ok ? "passed" : "failed"}: ${r.summary}` });
  const act = useApiMutation((a: string) => api.post<StudioItem>(`${vb}/${a}`, { note }), { ...inv, success: (r) => `v${r.version} is now ${r.status.replace("_", " ")}` });
  const newDraft = useApiMutation(() => api.post<StudioItem>(`${base}/draft`, { note: "" }), { ...inv, success: (r) => `Draft v${r.version} created`, onSuccess: (r) => setSel(r.version) });
  const deactivate = useApiMutation(() => api.post(`${base}/deactivate`), { ...inv, success: "Deactivated: agents no longer use this item" });

  async function loadDiff(other: number) {
    setDiffWith(other);
    const r = await api.get<{ changes: any[] }>(`${base}/diff?a=${other}&b=${v!.version}`);
    setDiff(r.changes);
  }

  if (q.isLoading) return <PageBody><Loading rows={6} /></PageBody>;
  if (q.error || !d || !v) return <PageBody><ErrorState error={q.error ?? "Not found"} /></PageBody>;
  const editable = ["draft", "rejected"].includes(v.status);
  const open = d.versions.find((x) => ["draft", "rejected", "in_review", "approved"].includes(x.status));
  const deps = d.dependencies;
  let specObj: Record<string, any> | null = null;
  try { specObj = JSON.parse(draft.spec || "{}"); } catch { /* invalid JSON: only the JSON editor can fix it */ }
  if (kind === "glossary_term" && !asJson && specObj === null) specObj = {};

  return (
    <>
      <PageHeader
        icon={meta ? <meta.icon className="size-4" /> : undefined}
        title={`${d.latest.name}`}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to={`/admin/studio/${kind}`} className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> {meta?.plural ?? kind}</Link>
            <span className="font-mono text-[11px]">{key}</span>
            {d.published ? <Badge variant="green">live: v{d.published.version}</Badge> : <Badge variant="amber">not published</Badge>}
            {d.latest.domain && <Badge variant="outline">{d.latest.domain}</Badge>}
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
          {!open && <Button size="sm" variant="outline" onClick={() => newDraft.mutate(undefined)}><FilePlus2 /> New draft from live</Button>}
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
              <Button size="sm" variant="outline" onClick={() => test.mutate(undefined)} disabled={test.isPending}><FlaskConical /> Test</Button>
              {editable && <Button size="sm" onClick={() => act.mutate("submit")} disabled={!v.validation?.ok}><Send /> Submit for review</Button>}
              {v.status === "in_review" && <Button size="sm" onClick={() => act.mutate("approve")}><Check /> Approve</Button>}
              {["in_review", "approved"].includes(v.status) && <Button size="sm" variant="outline" className="text-red-600" onClick={() => act.mutate("reject")}><X /> Reject</Button>}
              {v.status === "approved" && <Button size="sm" onClick={() => act.mutate("publish")}><Rocket /> Publish</Button>}
              {["superseded", "inactive"].includes(v.status) && <Button size="sm" variant="outline" onClick={() => window.confirm(`Roll back to v${v.version}?`) && act.mutate("restore")}><RotateCcw /> Roll back to this version</Button>}
              {v.status === "published" && <Button size="sm" variant="outline" className="text-red-600" onClick={() => window.confirm("Deactivate? Agents will stop using it.") && deactivate.mutate(undefined)}><Ban /> Deactivate</Button>}
            </div>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="definition">
              <TabsList>
                <TabsTrigger value="definition">Definition</TabsTrigger>
                <TabsTrigger value="validation">Validation {v.validation?.at ? (v.validation.ok ? "✓" : "✗") : ""}</TabsTrigger>
                <TabsTrigger value="test">Test {v.last_test?.at ? (v.last_test.ok ? "✓" : "✗") : ""}</TabsTrigger>
                <TabsTrigger value="dependencies">Dependencies</TabsTrigger>
                <TabsTrigger value="history">History</TabsTrigger>
              </TabsList>
              <TabsContent value="definition" className="space-y-3">
                <div className="grid gap-3 md:grid-cols-3">
                  <Field label="Name"><Input value={draft.name} disabled={!editable} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></Field>
                  <Field label="Owner"><Input value={draft.owner} disabled={!editable} onChange={(e) => setDraft({ ...draft, owner: e.target.value })} /></Field>
                  <Field label="Change note"><Input value={draft.change_note} disabled={!editable} onChange={(e) => setDraft({ ...draft, change_note: e.target.value })} /></Field>
                  <Field label="Description" className="md:col-span-3"><Textarea rows={2} value={draft.description} disabled={!editable} onChange={(e) => setDraft({ ...draft, description: e.target.value })} /></Field>
                </div>
                {kind === "glossary_term" && !asJson ? (
                  <>
                    {!editable && <p className="text-xs text-slate-500">This version is {v.status.replace("_", " ")} and read-only. Create a new draft from live to change it.</p>}
                    <GlossaryForm spec={specObj ?? {}} termName={draft.name} disabled={!editable} onChange={(o) => setDraft({ ...draft, spec: JSON.stringify(o, null, 2) })} />
                  </>
                ) : (
                  <Field label={editable ? "Definition (JSON)" : "Definition (read-only: create a new draft to change it)"}>
                    {editable ? <JsonEditor rows={22} value={draft.spec} onChange={(s) => setDraft({ ...draft, spec: s })} /> : (
                      <pre className="max-h-[480px] overflow-auto rounded-md bg-slate-50 p-3 font-mono text-[11.5px] text-slate-700">{draft.spec}</pre>
                    )}
                  </Field>
                )}
                {kind === "glossary_term" && (
                  <button type="button" className="text-xs text-blue-700 hover:underline disabled:text-slate-400" disabled={asJson && specObj === null} onClick={() => setAsJson(!asJson)}>
                    {asJson ? "Back to the form" : "Show as JSON"}
                  </button>
                )}
                {d.versions.length > 1 && (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-1 text-xs">
                      <span className="text-slate-500">Compare with</span>
                      {d.versions.filter((x) => x.version !== v.version).map((x) => (
                        <button key={x.version} onClick={() => loadDiff(x.version)} className={`rounded border px-1.5 py-0.5 ${diffWith === x.version ? "border-violet-400 bg-violet-50" : ""}`}>v{x.version}</button>
                      ))}
                    </div>
                    {diff && (diff.length ? <DataTable columns={["field", "before", "after"]} rows={diff.map((c) => ({ field: c.field, before: JSON.stringify(c.before), after: JSON.stringify(c.after) }))} /> : <p className="text-xs text-slate-500">No differences.</p>)}
                  </div>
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
                {meta?.testHint && <p className="text-xs text-slate-600">{meta.testHint} Tests never change what agents use.</p>}
                {kind === "metric" && (() => {
                  let parsed: Record<string, any> | null = null;
                  try { parsed = JSON.parse(testParams || "{}"); } catch { parsed = null; }
                  return parsed ? <MetricRetrievalForm spec={v.spec} params={parsed} onChange={(p) => setTestParams(JSON.stringify(p, null, 2))} />
                    : <p className="text-xs text-amber-700">Fix the JSON below to use the form.</p>;
                })()}
                <Field label="Test parameters (JSON)"><JsonEditor rows={4} value={testParams} onChange={setTestParams} /></Field>
                <TestOutput test={v.last_test} />
              </TabsContent>
              <TabsContent value="dependencies">
                <div className="grid gap-4 md:grid-cols-2 text-xs">
                  <div><div className="mb-1 font-semibold text-slate-700">Uses</div><pre className="rounded bg-slate-50 p-2 font-mono text-[11px]">{JSON.stringify(deps.uses, null, 2)}</pre></div>
                  <div><div className="mb-1 font-semibold text-slate-700">Used by</div><pre className="rounded bg-slate-50 p-2 font-mono text-[11px]">{JSON.stringify(deps.used_by, null, 2)}</pre></div>
                </div>
              </TabsContent>
              <TabsContent value="history" className="space-y-3">
                <KeyValue items={[["Created by", v.created_by], ["Created", formatDateTime(v.created_at)], ["Approved by", v.approved_by ?? "—"], ["Published", formatDateTime(v.published_at)]]} />
                <Field label="Review note (sent with approve / reject)"><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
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
