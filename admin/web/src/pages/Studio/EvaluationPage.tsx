import * as React from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, ClipboardCheck, Play } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { useEvalRun, useEvalRuns, useRegistry } from "@shared/hooks/studio";
import type { EvalRunRec } from "@shared/types";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, NativeSelect } from "@shared/components/ui";
import { DataTable, EmptyState, PageBody, PageHeader, Spinner, StatCard, StatusBadge } from "@shared/components/common";
import { formatDateTime, msToHuman } from "@shared/lib/utils";
import { IdentityPicker } from "./IdentityPicker";
import { AppLink } from "@shared/lib/apps";

export default function EvaluationPage() {
  const cases = useRegistry("eval_case", "?status=published");
  const runs = useEvalRuns();
  const [sel, setSel] = React.useState<string | null>(null);
  const [picked, setPicked] = React.useState<string[]>([]);
  const [cmp, setCmp] = React.useState<{ a: string; b: string }>({ a: "", b: "" });
  const [comparison, setComparison] = React.useState<any>(null);
  const run = useEvalRun(sel ?? runs.data?.[0]?.id);
  const start = useApiMutation(() => api.post<EvalRunRec>("/api/evaluation/runs", { case_keys: picked.length ? picked : null, label: "" }), {
    invalidate: [["eval-runs"], ["studio"]],
    success: (r) => `Run finished: ${r.summary.passed}/${r.summary.cases} passed`,
    onSuccess: (r) => setSel(r.id),
  });
  async function compare() {
    setComparison(await api.get(`/api/evaluation/compare?a=${cmp.a}&b=${cmp.b}`));
  }
  const r = run.data;
  return (
    <>
      <PageHeader
        icon={<ClipboardCheck className="size-4" />}
        title="Evaluation & Testing"
        description={<span className="flex items-center gap-2"><Link to="/admin" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Admin</Link> Run evaluation cases through the real agent before and after changing definitions.</span>}
        actions={
          <>
            <IdentityPicker />
            <Link to="/admin/studio/eval_case"><Button variant="outline">Manage cases</Button></Link>
            <Button onClick={() => start.mutate(undefined)} disabled={start.isPending}>{start.isPending ? <Spinner /> : <Play />} Run {picked.length ? `${picked.length} case(s)` : "all cases"}</Button>
          </>
        }
      />
      <PageBody className="space-y-4">
        <Card>
          <CardHeader><CardTitle>Evaluation cases</CardTitle></CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {(cases.data ?? []).map((c) => (
              <label key={c.key} className={`flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-1 text-xs ${picked.includes(c.key) ? "border-violet-400 bg-violet-50" : ""}`}>
                <input type="checkbox" checked={picked.includes(c.key)} onChange={(e) => setPicked(e.target.checked ? [...picked, c.key] : picked.filter((k) => k !== c.key))} />
                {c.name}
              </label>
            ))}
            {!cases.data?.length && <EmptyState title="No published evaluation cases" />}
          </CardContent>
        </Card>
        <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
          <Card>
            <CardHeader><CardTitle>Runs</CardTitle></CardHeader>
            <CardContent className="space-y-1">
              {(runs.data ?? []).map((x) => (
                <button key={x.id} onClick={() => setSel(x.id)} className={`flex w-full items-center gap-2 rounded-md border px-2 py-1.5 text-left text-xs ${(sel ?? runs.data?.[0]?.id) === x.id ? "border-violet-400 bg-violet-50" : "hover:bg-slate-50"}`}>
                  <span className="min-w-0 flex-1 truncate">{x.label}</span>
                  <Badge variant={x.summary.pass_rate === 1 ? "green" : "amber"}>{x.summary.passed}/{x.summary.cases}</Badge>
                </button>
              ))}
              {(runs.data?.length ?? 0) > 1 && (
                <div className="space-y-1 border-t pt-2">
                  <div className="text-[11px] font-semibold text-slate-600">Compare two runs</div>
                  {(["a", "b"] as const).map((k) => (
                    <NativeSelect key={k} className="h-7 text-xs" value={cmp[k]} onChange={(e) => setCmp({ ...cmp, [k]: e.target.value })}>
                      <option value="">{k === "a" ? "Before…" : "After…"}</option>
                      {(runs.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
                    </NativeSelect>
                  ))}
                  <Button size="sm" variant="outline" disabled={!cmp.a || !cmp.b} onClick={compare}>Compare</Button>
                </div>
              )}
            </CardContent>
          </Card>
          <div className="space-y-3">
            {comparison && (
              <Card>
                <CardHeader><CardTitle>Comparison: {comparison.regressions} regression(s), {comparison.fixes} fix(es)</CardTitle></CardHeader>
                <CardContent className="space-y-2">
                  <DataTable columns={["case", "before", "after", "change", "latency_delta_ms"]} rows={comparison.cases.map((c: any) => ({ ...c, before: String(c.before), after: String(c.after) }))} />
                  {comparison.definition_changes.length > 0 && <DataTable columns={["item", "before", "after"]} rows={comparison.definition_changes} />}
                </CardContent>
              </Card>
            )}
            {r ? (
              <>
                <div className="grid gap-3 sm:grid-cols-4">
                  <StatCard label="Pass rate" value={r.summary.pass_rate != null ? `${Math.round(r.summary.pass_rate * 100)}%` : "—"} tone={r.summary.pass_rate === 1 ? "green" : "amber"} />
                  <StatCard label="Mean latency" value={msToHuman(r.summary.latency_ms?.mean)} sub={`max ${msToHuman(r.summary.latency_ms?.max)}`} />
                  <StatCard label="Queries" value={r.summary.queries ?? 0} />
                  <StatCard label="LLM calls" value={r.summary.llm_calls ?? 0} sub="cost driver" />
                </div>
                {(r.results ?? []).map((res) => (
                  <Card key={res.case_key}>
                    <CardHeader>
                      <CardTitle className="flex items-center gap-2"><StatusBadge status={res.passed ? "ok" : "failed"} /> {res.case_key} <span className="text-xs font-normal text-slate-500">v{res.case_version}</span></CardTitle>
                      <span className="text-xs text-slate-500">{msToHuman(res.latency_ms)} · {res.query_count} queries {res.investigation_id && <AppLink className="text-blue-700 hover:underline" to={`/investigations/${res.investigation_id}`}>· trace</AppLink>}</span>
                    </CardHeader>
                    <CardContent>
                      {res.error && <p className="mb-2 text-xs text-red-700">{res.error}</p>}
                      <DataTable columns={["check", "result", "expected", "actual"]} rows={res.checks.map((c) => ({ check: c.check, result: c.passed ? "pass" : "FAIL", expected: JSON.stringify(c.expected), actual: JSON.stringify(c.actual)?.slice(0, 200) }))} />
                    </CardContent>
                  </Card>
                ))}
                <p className="text-xs text-slate-500">Run {r.id} · {formatDateTime(r.started_at)}. Failed checks are queued as agent observations in Governance; they never change a definition automatically.</p>
              </>
            ) : <EmptyState title="No evaluation runs yet" description="Run the cases to get a baseline before changing definitions." />}
          </div>
        </div>
      </PageBody>
    </>
  );
}
