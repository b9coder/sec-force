import * as React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowLeft, ArrowUp, Copy, Plus, Power, Save, Trash2 } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation, usePlaybookMeta } from "@shared/hooks/queries";
import type { Playbook, PlaybookStep } from "@shared/types";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Field, Input, NativeSelect, Switch, Textarea, InfoTip } from "@shared/components/ui";
import { ErrorState, ListInput, Loading, PageBody, PageHeader } from "@shared/components/common";
import { cn } from "@shared/lib/utils";

const TYPE_HELP: Record<string, string> = {
  relationship: "Resolve ontology relationships and verify they return rows.",
  sql: "Run a validated, read-only query. Use $params.x for capability parameters and $values.x for earlier outputs.",
  python: "Apply a registered, sandboxed analysis function to a dataset.",
  stats: "Statistical analysis: population stats, trends, baselines, distribution shift.",
  condition: "Evaluate a safe expression; stop or skip if it is false.",
  validate: "Check data quality (row counts, completeness) before analysing.",
  llm: "Ask the LLM for hypotheses. Output is always labelled as unconfirmed.",
  output: "Assemble the evidence-backed signal.",
  query: "Run an approved, parameterised query from the Query Registry (published version).",
  metric: "Compute a registered metric (published definition), optionally for the capability's subject and by a dimension.",
  sandbox: "Run analysis code in the isolated Python sandbox: no network, no secrets, time and memory limits. Inputs arrive as inputs['name'] DataFrames; assign `result`.",
  approval: "Human checkpoint: interactive plans that include this playbook wait for analyst approval.",
};
const TYPE_COLOR: Record<string, string> = { relationship: "violet", sql: "blue", python: "green", stats: "green", condition: "amber", validate: "amber", llm: "violet", output: "orange",
  query: "blue", metric: "blue", sandbox: "green", approval: "amber" };

function JsonField({ label, value, onChange, hint, rows = 4 }: { label: string; value: any; onChange: (v: any) => void; hint?: string; rows?: number }) {
  const [text, setText] = React.useState(JSON.stringify(value ?? {}, null, 2));
  const [err, setErr] = React.useState<string | null>(null);
  React.useEffect(() => setText(JSON.stringify(value ?? {}, null, 2)), [JSON.stringify(value)]);
  return (
    <Field label={label} hint={hint}>
      <Textarea
        rows={rows}
        className={cn("font-mono text-[11.5px]", err && "border-red-400")}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          try {
            onChange(JSON.parse(e.target.value || "{}"));
            setErr(null);
          } catch (x: any) {
            setErr(x.message);
          }
        }}
      />
      {err && <p className="text-[11px] text-red-700">{err}</p>}
    </Field>
  );
}

export default function PlaybookEditorPage() {
  const { key } = useParams();
  const nav = useNavigate();
  const meta = usePlaybookMeta();
  const q = useQuery({ queryKey: ["playbook", key], queryFn: () => api.get<Playbook>(`/api/playbooks/${key}`), enabled: !!key });
  const [pb, setPb] = React.useState<Playbook | null>(null);
  const [sel, setSel] = React.useState(0);
  const [dirty, setDirty] = React.useState(false);
  React.useEffect(() => {
    if (q.data) {
      setPb(structuredClone(q.data));
      setDirty(false);
    }
  }, [q.data]);

  const save = useApiMutation(() => api.put<Playbook>(`/api/playbooks/${key}`, { name: pb!.name, domain: pb!.domain, description: pb!.description, instructions: pb!.instructions, steps: pb!.steps, parameters: pb!.parameters, is_template: pb!.is_template }), {
    invalidate: [["playbooks"], ["playbook", key!], ["capability"]],
    success: (p: any) => (p.governed ? p.message : `Saved ${p.name} v${p.version}`),
    onSuccess: () => setDirty(false),
  });
  const status = useApiMutation((st: string) => api.post(`/api/playbooks/${key}/status/${st}`), { invalidate: [["playbook", key ?? ""], ["playbooks"]], success: (r: any) => r.status === "inactive" ? "Playbook deactivated: capabilities using it no longer run" : "Playbook activated" });
  const del = useApiMutation(() => api.del(`/api/playbooks/${key}`), { invalidate: [["playbooks"]], success: "Playbook deleted", onSuccess: () => nav("/admin/playbooks") });

  if (q.isLoading || (!pb && !q.error)) return <PageBody><Loading rows={6} /></PageBody>;
  if (q.error || !pb) return <PageBody><ErrorState error={q.error} /></PageBody>;

  const update = (p: Partial<Playbook>) => {
    setPb({ ...pb, ...p });
    setDirty(true);
  };
  const steps = pb.steps;
  const setStep = (i: number, s: Partial<PlaybookStep>) => update({ steps: steps.map((x, j) => (j === i ? { ...x, ...s } : x)) });
  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= steps.length) return;
    const n = steps.slice();
    [n[i], n[j]] = [n[j], n[i]];
    update({ steps: n });
    setSel(j);
  };
  const addStep = (type: string) => {
    const base: PlaybookStep = { id: `step_${steps.length + 1}`, type, name: `New ${type} step` };
    if (type === "sql") Object.assign(base, { query: "SELECT ...", output: "data" });
    if (type === "condition") Object.assign(base, { expression: "flagged_count > 0", else: "stop", message: "" });
    if (type === "validate") Object.assign(base, { input: "metrics", rules: { min_rows: 10 } });
    if (type === "relationship") Object.assign(base, { relationships: [], limit: 1000 });
    if (type === "query") Object.assign(base, { query_key: "", params: {}, output: "data" });
    if (type === "metric") Object.assign(base, { metric_key: "", output: "metric" });
    if (type === "sandbox") Object.assign(base, { inputs: [], code: "df = inputs['data']\nresult = {'values': {'rows': len(df)}}" });
    if (type === "approval") Object.assign(base, { reason: "Analyst approval required before continuing" });
    const n = [...steps.slice(0, sel + 1), base, ...steps.slice(sel + 1)];
    update({ steps: n });
    setSel(Math.min(sel + 1, n.length - 1));
  };
  const s = steps[sel];
  const fns = (meta.data?.functions ?? []).filter((f) => !s || f.kind === s.type || (s.type === "python" && f.kind === "python"));

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title={pb.name}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/admin/playbooks" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Playbooks</Link>
            <span className="font-mono text-[11px]">{pb.key}</span>
            <Badge variant="outline">v{pb.version}</Badge>
            <Badge variant={pb.status === "draft" ? "amber" : pb.status === "inactive" ? "red" : "green"}>{pb.status ?? "published"}</Badge>
            {pb.revisions?.filter((r) => !["published", "superseded"].includes(r.status)).map((r) => (
              <Link key={r.version} to={`/admin/studio/playbook_revision/${pb.key}`}><Badge variant="amber">revision v{r.version} {r.status}</Badge></Link>
            ))}
            {pb.used_by?.map((u) => <Link key={u.id} to={`/admin/catalog/${u.id}`}><Badge variant="blue">{u.id}</Badge></Link>)}
          </span>
        }
        actions={
          <>
            {dirty && <span className="text-xs text-amber-700">Unsaved changes</span>}
            <Button variant="outline" onClick={() => (pb.status === "inactive" || window.confirm(`Deactivate this playbook? ${pb.used_by?.length ?? 0} capabilit${pb.used_by?.length === 1 ? "y" : "ies"} using it will stop running until it is activated again.`)) && status.mutate(pb.status === "inactive" ? "published" : "inactive")}>
              <Power /> {pb.status === "inactive" ? "Activate" : "Deactivate"}
            </Button>
            <Button variant="ghost" className="text-red-600" onClick={() => window.confirm("Delete this playbook?") && del.mutate(undefined)}><Trash2 /></Button>
            <Button onClick={() => save.mutate(undefined)} disabled={!dirty || save.isPending}><Save /> Save version</Button>
          </>
        }
      />
      <div className="grid min-h-0 flex-1 gap-4 overflow-hidden p-6 lg:grid-cols-[minmax(0,380px)_minmax(0,1fr)]">
        <div className="flex min-h-0 flex-col gap-4 overflow-y-auto">
          <Card>
            <CardHeader><CardTitle>Playbook</CardTitle></CardHeader>
            <CardContent className="space-y-3">
              <Field label="Name"><Input value={pb.name} onChange={(e) => update({ name: e.target.value })} /></Field>
              <Field label="Description"><Textarea rows={2} value={pb.description} onChange={(e) => update({ description: e.target.value })} /></Field>
              <Field label="Instructions" hint="Plain-language procedure the steps implement"><Textarea rows={4} value={pb.instructions} onChange={(e) => update({ instructions: e.target.value })} /></Field>
              <div className="flex items-center gap-2 text-xs text-slate-600"><Switch checked={pb.is_template} onCheckedChange={(v) => update({ is_template: v })} /> Template <InfoTip label="Template" content="Templates are offered as a starting point when someone creates a new playbook." /></div>
              <JsonField label="Default parameters" value={pb.parameters} onChange={(v) => update({ parameters: v })} hint="Merged under each capability's parameters" rows={6} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Steps ({steps.length})</CardTitle>
              <NativeSelect className="h-7 w-36 text-xs" value="" onChange={(e) => e.target.value && addStep(e.target.value)}>
                <option value="">+ Add step…</option>
                {(meta.data?.step_types ?? []).map((t) => <option key={t} value={t}>{t}</option>)}
              </NativeSelect>
            </CardHeader>
            <CardContent className="space-y-1">
              {steps.map((st, i) => (
                <button key={i} onClick={() => setSel(i)} className={cn("flex w-full items-center gap-2 rounded-md border px-2.5 py-2 text-left text-xs", i === sel ? "border-blue-300 bg-blue-50" : "hover:bg-slate-50")}>
                  <span className="w-4 text-right text-slate-400">{i + 1}</span>
                  <Badge variant={(TYPE_COLOR[st.type] as any) ?? "secondary"}>{st.type}</Badge>
                  <span className="min-w-0 flex-1 truncate text-slate-800">{st.name ?? st.id}</span>
                  {st.optional && <span className="text-[10px] text-slate-400">optional</span>}
                </button>
              ))}
              {!steps.length && <p className="py-3 text-center text-xs text-muted-foreground">No steps yet. Add one above.</p>}
            </CardContent>
          </Card>
        </div>
        <div className="min-h-0 overflow-y-auto">
          {s ? (
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>Step {sel + 1}: {s.name ?? s.id}</CardTitle>
                  <p className="mt-0.5 text-xs text-muted-foreground">{TYPE_HELP[s.type]}</p>
                </div>
                <div className="flex gap-1">
                  <Button size="icon-sm" variant="ghost" onClick={() => move(sel, -1)} aria-label="Move up"><ArrowUp /></Button>
                  <Button size="icon-sm" variant="ghost" onClick={() => move(sel, 1)} aria-label="Move down"><ArrowDown /></Button>
                  <Button size="icon-sm" variant="ghost" onClick={() => { update({ steps: [...steps.slice(0, sel + 1), { ...s, id: `${s.id}_copy` }, ...steps.slice(sel + 1)] }); setSel(sel + 1); }} aria-label="Duplicate"><Copy /></Button>
                  <Button size="icon-sm" variant="ghost" className="text-red-600" onClick={() => { update({ steps: steps.filter((_, j) => j !== sel) }); setSel(Math.max(0, sel - 1)); }} aria-label="Delete step"><Trash2 /></Button>
                </div>
              </CardHeader>
              <CardContent className="grid gap-3 sm:grid-cols-2">
                <Field label="Step id"><Input value={s.id} onChange={(e) => setStep(sel, { id: e.target.value.replace(/[^a-z0-9_]/gi, "_") })} /></Field>
                <Field label="Type">
                  <NativeSelect value={s.type} onChange={(e) => setStep(sel, { type: e.target.value })}>
                    {(meta.data?.step_types ?? []).map((t) => <option key={t}>{t}</option>)}
                  </NativeSelect>
                </Field>
                <Field label="Name" className="sm:col-span-2"><Input value={s.name ?? ""} onChange={(e) => setStep(sel, { name: e.target.value })} /></Field>
                <Field label="Description" className="sm:col-span-2"><Textarea rows={2} value={s.description ?? ""} onChange={(e) => setStep(sel, { description: e.target.value })} /></Field>

                {s.type === "sql" && (
                  <>
                    <Field label="Query" className="sm:col-span-2" hint="Literal SQL or a reference such as $params.query. Bind parameters: :as_of, :since, :prior_since, :lookback_days, :ids">
                      <Textarea rows={10} className="font-mono text-[11.5px]" value={s.query ?? ""} onChange={(e) => setStep(sel, { query: e.target.value })} />
                    </Field>
                    <Field label="Output dataset name"><Input value={s.output ?? ""} onChange={(e) => setStep(sel, { output: e.target.value })} /></Field>
                    <JsonField label="Extra bind params" value={s.params ?? {}} onChange={(v) => setStep(sel, { params: v })} hint='e.g. {"ids": "$values.flagged_ids"}' rows={3} />
                  </>
                )}
                {s.type === "relationship" && (
                  <>
                    <Field label="Relationships" className="sm:col-span-2" hint="Relationship keys; empty = the capability's required relationships">
                      <ListInput value={s.relationships ?? []} onChange={(v) => setStep(sel, { relationships: v })} />
                    </Field>
                    <Field label="Row limit"><Input type="number" value={s.limit ?? 1000} onChange={(e) => setStep(sel, { limit: Number(e.target.value) })} /></Field>
                  </>
                )}
                {["python", "stats", "output", "llm"].includes(s.type) && (
                  <>
                    <Field label="Function">
                      <NativeSelect value={s.function ?? ""} onChange={(e) => setStep(sel, { function: e.target.value || undefined })}>
                        <option value="">{s.type === "llm" ? "llm_hypotheses (default)" : s.type === "output" ? "build_signal (default)" : "Select…"}</option>
                        {fns.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                      </NativeSelect>
                      {s.function && <p className="text-[11px] text-muted-foreground">{meta.data?.functions.find((f) => f.name === s.function)?.description}</p>}
                    </Field>
                    <Field label="Input dataset"><Input value={s.input ?? ""} onChange={(e) => setStep(sel, { input: e.target.value })} placeholder="metrics" /></Field>
                    <div className="sm:col-span-2"><JsonField label="Arguments" value={s.args ?? {}} onChange={(v) => setStep(sel, { args: v })} rows={6} /></div>
                  </>
                )}
                {s.type === "condition" && (
                  <>
                    <Field label="Expression" className="sm:col-span-2" hint="Safe expression over values, e.g. flagged_count > 0"><Input className="font-mono" value={s.expression ?? ""} onChange={(e) => setStep(sel, { expression: e.target.value })} /></Field>
                    <Field label="If false">
                      <NativeSelect value={s.else ?? "stop"} onChange={(e) => setStep(sel, { else: e.target.value })}>
                        <option value="stop">Stop (no signal)</option><option value="continue">Continue</option>
                      </NativeSelect>
                    </Field>
                    <Field label="Message when false"><Input value={s.message ?? ""} onChange={(e) => setStep(sel, { message: e.target.value })} /></Field>
                  </>
                )}
                {s.type === "validate" && (
                  <>
                    <Field label="Input dataset"><Input value={s.input ?? ""} onChange={(e) => setStep(sel, { input: e.target.value })} /></Field>
                    <div className="sm:col-span-2"><JsonField label="Rules" value={s.rules ?? {}} onChange={(v) => setStep(sel, { rules: v })} hint='e.g. {"min_rows": 10, "min_completeness": 0.7}' /></div>
                  </>
                )}
                {s.type === "query" && (
                  <>
                    <Field label="Approved query key" hint="From the Query Registry, e.g. vm.open_by_owner"><Input className="font-mono" value={s.query_key ?? ""} onChange={(e) => setStep(sel, { query_key: e.target.value })} /></Field>
                    <Field label="Output dataset name"><Input value={s.output ?? ""} onChange={(e) => setStep(sel, { output: e.target.value })} /></Field>
                    <div className="sm:col-span-2"><JsonField label="Parameters" value={s.params ?? {}} onChange={(v) => setStep(sel, { params: v })} hint='e.g. {"ids": "$scope_ids", "limit": 20}' rows={3} /></div>
                  </>
                )}
                {s.type === "metric" && (
                  <>
                    <Field label="Metric key" hint="From the Metric Registry, e.g. remediation_rate"><Input className="font-mono" value={s.metric_key ?? ""} onChange={(e) => setStep(sel, { metric_key: e.target.value })} /></Field>
                    <Field label="Dimension" hint="Optional, e.g. owner"><Input value={s.dimension ?? ""} onChange={(e) => setStep(sel, { dimension: e.target.value || undefined })} /></Field>
                    <Field label="Window (days)"><Input type="number" value={s.window_days ?? ""} onChange={(e) => setStep(sel, { window_days: e.target.value ? Number(e.target.value) : undefined })} /></Field>
                    <Field label="For the capability's subject">
                      <div className="flex h-8 items-center gap-2 text-xs text-slate-600"><Switch checked={!!s.subject} onCheckedChange={(v) => setStep(sel, { subject: v })} /> Restrict to the subject entities</div>
                    </Field>
                    <Field label="Output dataset name"><Input value={s.output ?? ""} onChange={(e) => setStep(sel, { output: e.target.value })} /></Field>
                  </>
                )}
                {s.type === "sandbox" && (
                  <>
                    <Field label="Input datasets" className="sm:col-span-2" hint="Earlier step outputs passed as DataFrames">
                      <ListInput value={s.inputs ?? []} onChange={(v) => setStep(sel, { inputs: v })} />
                    </Field>
                    <Field label="Python code" className="sm:col-span-2" hint="pandas, numpy, math, statistics, json, collections, itertools, datetime, functools, re. No file, network or OS access.">
                      <Textarea rows={14} className="font-mono text-[11.5px]" value={s.code ?? ""} onChange={(e) => setStep(sel, { code: e.target.value })} />
                    </Field>
                  </>
                )}
                {s.type === "approval" && (
                  <Field label="Reason shown to the analyst" className="sm:col-span-2"><Input value={s.reason ?? ""} onChange={(e) => setStep(sel, { reason: e.target.value })} /></Field>
                )}
                <Field label="Depends on" hint="Earlier step ids; this step is skipped unless they all succeeded">
                  <ListInput value={s.depends_on ?? []} onChange={(v) => setStep(sel, { depends_on: v.length ? v : undefined })} />
                </Field>
                <Field label="Run only when" hint="Optional safe expression"><Input className="font-mono" value={s.when ?? ""} onChange={(e) => setStep(sel, { when: e.target.value || undefined })} /></Field>
                <Field label="Optional step">
                  <div className="flex h-8 items-center gap-2 text-xs text-slate-600"><Switch checked={!!s.optional} onCheckedChange={(v) => setStep(sel, { optional: v })} /> Failure does not stop the playbook</div>
                </Field>
              </CardContent>
            </Card>
          ) : (
            <Card className="p-6 text-center text-sm text-muted-foreground">Select or add a step.</Card>
          )}
          <div className="mt-3 flex justify-end">
            <Button size="sm" variant="outline" onClick={() => addStep("sql")}><Plus /> Insert SQL step after selection</Button>
          </div>
        </div>
      </div>
    </div>
  );
}
