import * as React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Copy, FlaskConical, History, Pencil, Power, Send, Trash2 } from "lucide-react";
import { CapabilityGovernance } from "./CapabilityGovernance";
import { toast } from "sonner";
import { api } from "@shared/services/api";
import { useApiMutation, useCapability } from "@shared/hooks/queries";
import type { Insight } from "@shared/types";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Input, Tabs, TabsContent, TabsList, TabsTrigger } from "@shared/components/ui";
import { ErrorState, KeyValue, Loading, PageBody, PageHeader, SqlBlock, StatusBadge, TagList, DomainBadge, EmptyState, Spinner } from "@shared/components/common";
import { InsightList } from "@shared/components/insights/InsightCard";
import { formatDateTime, msToHuman } from "@shared/lib/utils";
import { CapabilityForm } from "./CapabilityForm";
import { PerspectiveCards } from "./PerspectiveCards";
import { AnalyticsTypeBadge } from "@shared/components/insights/Perspective";

interface TestResult {
  status: string;
  signals: Insight[];
  steps: { id: string; type: string; name: string; status: string; duration_ms: number; output?: any; error?: string }[];
  queries: { purpose: string; sql: string; rows?: number; duration_ms?: number; status?: string }[];
  error?: string | null;
  message?: string | null;
  duration_ms: number;
  as_of: string;
}

export default function CapabilityDetailPage() {
  const { id } = useParams();
  const nav = useNavigate();
  const q = useCapability(id);
  const [editing, setEditing] = React.useState(false);
  const [lookback, setLookback] = React.useState("");
  const [test, setTest] = React.useState<TestResult | null>(null);
  const [testing, setTesting] = React.useState(false);
  const [tab, setTab] = React.useState("overview");
  const status = useApiMutation((s: string) => api.post(`/api/capabilities/${id}/status/${s}`), { invalidate: [["capabilities"], ["capability", id!]], success: "Status updated" });
  const restore = useApiMutation((v: number) => api.post(`/api/capabilities/${id}/versions/${v}/restore`), { invalidate: [["capabilities"], ["capability", id!], ["capability-usage", id!]], success: (r: any) => (r?.governed ? r.message : "Version restored") });
  const clone = useApiMutation(() => api.post<{ id: string }>(`/api/capabilities/${id}/clone`), { invalidate: [["capabilities"]], success: (r) => `Cloned as draft ${r.id}`, onSuccess: (r) => nav(`/admin/catalog/${r.id}`) });
  const submit = useApiMutation(() => api.post<any>(`/api/capabilities/${id}/submit`), { invalidate: [["capability-usage", id!]], success: (r) => r.message });
  const del = useApiMutation(() => api.del(`/api/capabilities/${id}`), { invalidate: [["capabilities"]], success: "Capability deleted", onSuccess: () => nav("/admin/catalog") });
  const c = q.data;

  async function runTest() {
    setTesting(true);
    setTab("test");
    try {
      const r = await api.post<TestResult>(`/api/capabilities/${id}/test`, { lookback_days: lookback ? Number(lookback) : null });
      setTest(r);
      q.refetch();
    } catch (e: any) {
      toast.error(e.message);
    } finally {
      setTesting(false);
    }
  }

  if (q.isLoading) return <PageBody><Loading rows={6} /></PageBody>;
  if (q.error || !c) return <PageBody><ErrorState error={q.error ?? "Not found"} /></PageBody>;
  const p = c.parameters ?? {};

  return (
    <>
      <PageHeader
        title={`${c.id} · ${c.name}`}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/admin/catalog" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Catalog</Link>
            <DomainBadge domain={c.domain} />
            <AnalyticsTypeBadge type={c.analytics_type} />
            <StatusBadge status={c.status} />
            <Badge variant="outline">v{c.version}</Badge>
            <Badge variant={c.approval_status === "published" ? "green" : "amber"}>{c.approval_status ?? "published"}</Badge>
            {c.category && <Badge variant="secondary" title="Kind of request this capability serves (not its analytical perspective)">request: {c.category}</Badge>}
            <span>Priority {c.priority}</span>
          </span>
        }
        actions={
          <>
            <Input className="w-28" placeholder="Lookback d" value={lookback} onChange={(e) => setLookback(e.target.value.replace(/\D/g, ""))} />
            <Button variant="secondary" onClick={runTest} disabled={testing}>{testing ? <Spinner /> : <FlaskConical />} Test run</Button>
            <Button variant="outline" onClick={() => setEditing(true)}><Pencil /> Edit</Button>
            <Button variant="outline" onClick={() => clone.mutate(undefined)}><Copy /> Clone</Button>
            {c.approval_status !== "published" && <Button variant="outline" onClick={() => submit.mutate(undefined)}><Send /> Submit for review</Button>}
            <Button variant="outline" onClick={() => status.mutate(c.status === "active" ? "inactive" : "active")}><Power /> {c.status === "active" ? "Deactivate" : "Activate"}</Button>
            <Button variant="ghost" className="text-red-600" onClick={() => window.confirm(`Delete ${c.id}?`) && del.mutate(undefined)}><Trash2 /></Button>
          </>
        }
      />
      <PageBody>
        {c.readiness?.length ? (
          <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">Not executable: {c.readiness.join("; ")}</div>
        ) : null}
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="overview">Overview</TabsTrigger>
            <TabsTrigger value="logic">Logic & parameters</TabsTrigger>
            <TabsTrigger value="playbook">Playbook</TabsTrigger>
            <TabsTrigger value="test">Test results</TabsTrigger>
            <TabsTrigger value="versions">Versions ({c.versions?.length ?? 0})</TabsTrigger>
            <TabsTrigger value="governance">Governance & usage</TabsTrigger>
          </TabsList>
          <TabsContent value="overview" className="space-y-4">
            <PerspectiveCards capability={c} />
            <div className="grid gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader><CardTitle>Definition</CardTitle></CardHeader>
                <CardContent>
                  <KeyValue items={[
                    ["Description", c.description],
                    ["Business objective", c.business_objective],
                    ["Methodology", c.methodology],
                    ["Detection criteria", c.detection_criteria],
                    ["Time windows", c.time_windows?.map((t) => `${t}d`).join(", ")],
                    ["Dimensions", <TagList items={c.dimensions} />],
                    ["Default severity", c.default_severity ?? "rule-based"],
                  ]} />
                </CardContent>
              </Card>
              <div className="space-y-4">
                <Card>
                  <CardHeader><CardTitle>Ontology requirements</CardTitle></CardHeader>
                  <CardContent>
                    <KeyValue items={[
                      ["Entities", <TagList items={c.required_entities} variant="outline" />],
                      ["Relationships", <TagList items={c.required_relationships} variant="outline" />],
                      ["Attributes", <TagList items={c.required_attributes} variant="outline" />],
                    ]} />
                  </CardContent>
                </Card>
                <Card>
                  <CardHeader><CardTitle>Agent selection & output</CardTitle></CardHeader>
                  <CardContent>
                    <KeyValue items={[
                      ["Keywords", <TagList items={c.keywords} />],
                      ["Example questions", <ul className="list-disc pl-4 text-xs">{c.example_questions.map((x) => <li key={x}>{x}</li>)}</ul>],
                      ["Recommended actions", <ul className="list-disc pl-4 text-xs">{c.recommended_actions.map((x) => <li key={x}>{x}</li>)}</ul>],
                      ["Last test", c.last_test_status ? <span className="text-xs"><StatusBadge status={c.last_test_status} /> {formatDateTime(c.last_test_at)} · {c.last_test_summary}</span> : "Never"],
                    ]} />
                  </CardContent>
                </Card>
              </div>
            </div>
          </TabsContent>
          <TabsContent value="logic" className="space-y-3">
            {typeof p.sql === "string" && <SqlBlock sql={p.sql} title="Metric query (parameters.sql)" maxHeight={360} />}
            {typeof p.trend_query === "string" && <SqlBlock sql={p.trend_query} title="Trend query (parameters.trend_query)" />}
            {p.criteria && <SqlBlock sql={String(p.criteria)} title="Executable detection criteria (safe expression)" />}
            <Card>
              <CardHeader><CardTitle>All parameters</CardTitle></CardHeader>
              <CardContent><pre className="max-h-[480px] overflow-auto rounded-md bg-slate-50 p-3 text-[11.5px]">{JSON.stringify(p, null, 2)}</pre></CardContent>
            </Card>
          </TabsContent>
          <TabsContent value="playbook">
            {c.playbook ? (
              <Card>
                <CardHeader>
                  <CardTitle>{c.playbook.name}</CardTitle>
                  <Link to={`/admin/playbooks/${c.playbook.key}`}><Button size="sm" variant="outline"><Pencil /> Open in editor</Button></Link>
                </CardHeader>
                <CardContent>
                  <p className="mb-3 text-[13px] text-slate-600">{c.playbook.description}</p>
                  <ol className="space-y-1.5">
                    {c.playbook.steps.map((s, i) => (
                      <li key={s.id} className="flex items-start gap-2 text-[13px]">
                        <span className="w-5 text-right text-slate-400">{i + 1}.</span>
                        <Badge variant="outline">{s.type}</Badge>
                        <div><div className="font-medium text-slate-800">{s.name ?? s.id}</div>{s.description && <div className="text-xs text-muted-foreground">{s.description}</div>}</div>
                      </li>
                    ))}
                  </ol>
                </CardContent>
              </Card>
            ) : <EmptyState title="No playbook attached" />}
          </TabsContent>
          <TabsContent value="test" className="space-y-3">
            {testing && <Loading rows={4} />}
            {!testing && !test && <EmptyState title="Not tested in this session" description="Run a test to execute the playbook against current data and see signals, step outputs and queries." action={<Button onClick={runTest}><FlaskConical /> Test run</Button>} />}
            {test && !testing && (
              <>
                <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
                  <StatusBadge status={test.status} /> <span>{test.signals.length} signal(s)</span> <span>{test.queries.length} queries</span> <span>{msToHuman(test.duration_ms)}</span> <span>data as of {test.as_of}</span>
                  {(test.error || test.message) && <span className="text-amber-700">{test.error ?? test.message}</span>}
                </div>
                {test.signals.length > 0 ? <InsightList insights={test.signals} expandFirst /> : <EmptyState title="No signal detected" description="The detection criteria were not met for the current data. This is a valid outcome." />}
                <Card>
                  <CardHeader><CardTitle>Playbook steps</CardTitle></CardHeader>
                  <CardContent className="space-y-1">
                    {test.steps.map((s) => (
                      <details key={s.id} className="rounded-md border px-2.5 py-1.5 text-xs">
                        <summary className="flex cursor-pointer items-center gap-2">
                          <Badge variant="outline">{s.type}</Badge><span className="font-medium">{s.name}</span><StatusBadge status={s.status} /><span className="ml-auto text-muted-foreground">{msToHuman(s.duration_ms)}</span>
                        </summary>
                        {s.error && <p className="mt-1 text-red-700">{s.error}</p>}
                        <pre className="mt-1 max-h-60 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(s.output ?? {}, null, 2)}</pre>
                      </details>
                    ))}
                  </CardContent>
                </Card>
                <div className="space-y-2">
                  {test.queries.map((qq, i) => <SqlBlock key={i} sql={qq.sql} title={qq.purpose} meta={<span>{qq.rows ?? 0} rows · {qq.duration_ms ?? 0} ms</span>} maxHeight={160} />)}
                </div>
              </>
            )}
          </TabsContent>
          <TabsContent value="governance">
            <CapabilityGovernance id={c.id} capability={c} />
          </TabsContent>
          <TabsContent value="versions">
            <Card>
              <CardContent className="space-y-1 pt-3">
                {(c.versions ?? []).map((v) => (
                  <div key={v.version} className="flex items-center gap-3 rounded-md px-2 py-1.5 text-[13px] hover:bg-slate-50">
                    <History className="size-4 text-slate-400" />
                    <Badge variant={v.version === c.version ? "green" : "secondary"}>v{v.version}</Badge>
                    <span className="flex-1 text-slate-700">{v.change_note}</span>
                    <span className="text-xs text-muted-foreground">{formatDateTime(v.created_at)}</span>
                    {v.version !== c.version && <Button size="sm" variant="outline" onClick={() => restore.mutate(v.version)}>Restore</Button>}
                  </div>
                ))}
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </PageBody>
      <CapabilityForm open={editing} onOpenChange={setEditing} capability={c} />
    </>
  );
}
