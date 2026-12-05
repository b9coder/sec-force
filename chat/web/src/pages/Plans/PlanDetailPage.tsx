import * as React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Ban, Check, PencilLine, Play, RotateCcw, X } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { usePlan } from "@shared/hooks/studio";
import type { AnalysisPlan } from "@shared/types";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Input, Table, TBody, TD, TH, THead, TR } from "@shared/components/ui";
import { ErrorState, KeyValue, Loading, PageBody, PageHeader, Spinner, StatusBadge, TagList } from "@shared/components/common";
import { formatDateTime, msToHuman } from "@shared/lib/utils";

export function PlanSteps({ plan, onRetry, retrying }: { plan: AnalysisPlan; onRetry?: (stepId: string) => void; retrying?: boolean }) {
  return (
    <Table>
      <THead><TR><TH>#</TH><TH>Step</TH><TH>Type</TH><TH>Depends on</TH><TH>Status</TH><TH>Attempts</TH><TH>Time</TH><TH /></TR></THead>
      <TBody>
        {(plan.steps ?? []).map((s) => (
          <TR key={s.id}>
            <TD className="text-xs text-slate-400">{s.step_id}</TD>
            <TD className="max-w-lg text-xs">
              <div className="text-slate-800">{s.title}</div>
              {s.condition && <div className="text-[11px] text-slate-500">only if {s.condition}</div>}
              {s.ref?.key && <div className="font-mono text-[10.5px] text-slate-500">{s.ref.kind}:{s.ref.key}{s.ref.version ? ` v${s.ref.version}` : ""}</div>}
              {s.error && <div className="text-[11px] text-red-700">{s.error}</div>}
            </TD>
            <TD><Badge variant="secondary">{s.kind}</Badge></TD>
            <TD className="text-xs">{s.depends_on.join(", ")}</TD>
            <TD><StatusBadge status={s.status} /></TD>
            <TD className="text-xs">{s.attempts || ""}</TD>
            <TD className="text-xs">{s.duration_ms ? msToHuman(s.duration_ms) : ""}</TD>
            <TD>{onRetry && ["failed", "skipped", "cancelled"].includes(s.status) && ["capability", "query", "metric"].includes(s.kind) && (
              <Button size="sm" variant="outline" disabled={retrying} onClick={() => onRetry(s.step_id)}><RotateCcw /> Retry</Button>
            )}</TD>
          </TR>
        ))}
      </TBody>
    </Table>
  );
}

export default function PlanDetailPage() {
  const { id } = useParams();
  const nav = useNavigate();
  const q = usePlan(id);
  const [instruction, setInstruction] = React.useState("");
  const [note, setNote] = React.useState("");
  const inv = { invalidate: [["plan", id!], ["plans"], ["investigations"], ["conversations"]] };
  const approve = useApiMutation(() => api.post<any>(`/api/plans/${id}/approve`, { note }), { ...inv, success: (r) => `Plan approved: investigation ${r.result.status}` });
  const reject = useApiMutation(() => api.post<any>(`/api/plans/${id}/reject`, { note }), { ...inv, success: "Plan rejected" });
  const revise = useApiMutation(() => api.post<any>(`/api/plans/${id}/revise`, { instruction }), {
    ...inv, success: (r) => `Revision r${r.plan.revision} created${r.issues.length ? ` (${r.issues.join("; ")})` : ""}`, onSuccess: (r) => { setInstruction(""); nav(`/plans/${r.plan.id}`); },
  });
  const retry = useApiMutation((step: string) => api.post(`/api/plans/${id}/steps/${step}/retry`), { ...inv, success: "Step retried" });
  const resume = useApiMutation(() => api.post(`/api/plans/${id}/resume`), { ...inv, success: "Plan resumed" });
  const cancel = useApiMutation(() => api.post(`/api/plans/${id}/cancel`, { note }), { ...inv, success: "Plan cancelled" });

  if (q.isLoading) return <PageBody><Loading rows={6} /></PageBody>;
  if (q.error || !q.data) return <PageBody><ErrorState error={q.error ?? "Not found"} /></PageBody>;
  const p = q.data;
  const awaiting = p.status === "awaiting_approval";
  const busy = approve.isPending || reject.isPending || revise.isPending;
  const v = p.versions ?? {};
  return (
    <>
      <PageHeader
        title={p.question || p.objective}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/plans" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Plans</Link>
            <Badge variant="secondary">{p.category}</Badge><span>{p.complexity} complexity</span>
            <StatusBadge status={p.status} />
            {p.revision > 1 && <Badge variant="outline">revision {p.revision}</Badge>}
            {p.parent_id && <Link className="text-blue-700 hover:underline" to={`/plans/${p.parent_id}`}>previous revision</Link>}
            {p.investigation && <Link className="text-blue-700 hover:underline" to={`/investigations/${p.investigation.id}`}>investigation ({p.investigation.status})</Link>}
          </span>
        }
        actions={
          <>
            {awaiting && <Button onClick={() => approve.mutate(undefined)} disabled={busy}>{approve.isPending ? <Spinner /> : <Check />} Approve and run</Button>}
            {awaiting && <Button variant="outline" onClick={() => reject.mutate(undefined)} disabled={busy}><X /> Reject</Button>}
            {p.status === "failed" && <Button variant="outline" onClick={() => resume.mutate(undefined)} disabled={resume.isPending}><Play /> Resume from failed steps</Button>}
            {!["completed", "failed", "cancelled"].includes(p.status) && !awaiting && <Button variant="ghost" className="text-red-600" onClick={() => cancel.mutate(undefined)}><Ban /> Cancel</Button>}
          </>
        }
      />
      <PageBody className="space-y-4">
        {awaiting && (
          <Card className="border-violet-200 bg-violet-50/40">
            <CardContent className="space-y-2 pt-4">
              <div className="text-[13px] font-semibold text-violet-900">This plan is waiting for your approval</div>
              {(p.spec.approval_reasons ?? []).length > 0 && <p className="text-xs text-violet-900">Why: {p.spec.approval_reasons.join("; ")}</p>}
              <div className="flex gap-2">
                <Input placeholder="Change the plan in plain language, e.g. “also include VM-014”, “only the last 30 days”, “no Python”" value={instruction} onChange={(e) => setInstruction(e.target.value)} />
                <Button variant="outline" onClick={() => revise.mutate(undefined)} disabled={instruction.length < 3 || busy}><PencilLine /> Revise plan</Button>
              </div>
              <Input placeholder="Note for the approval record (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
            </CardContent>
          </Card>
        )}
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
          <Card>
            <CardHeader><CardTitle>Steps</CardTitle></CardHeader>
            <CardContent><PlanSteps plan={p} onRetry={(s) => retry.mutate(s)} retrying={retry.isPending} /></CardContent>
          </Card>
          <div className="space-y-4">
            <Card>
              <CardHeader><CardTitle>Plan</CardTitle></CardHeader>
              <CardContent className="space-y-2 text-xs">
                <p className="text-slate-700">{p.objective}</p>
                <KeyValue items={[
                  ["Domains", (p.spec.scope?.domains ?? []).join(", ") || "—"],
                  ["Subject", (p.spec.scope?.subject_names ?? []).join(", ") || "—"],
                  ["Time window", p.spec.scope?.time_window_days ? `${p.spec.scope.time_window_days} days` : "capability default"],
                  ["Dimension", p.spec.dimension ?? "—"],
                  ["Methods", (p.spec.execution_methods ?? []).join(", ")],
                  ["Python", p.spec.uses_python ? "yes (sandboxed)" : "no"],
                  ["Expected outputs", (p.spec.expected_outputs ?? []).join(", ") || "—"],
                  ["Budget", p.spec.budget ? `${p.spec.budget.max_queries} queries · ${p.spec.budget.max_rows} rows · ${p.spec.budget.max_capabilities} capabilities` : "—"],
                  ["Approved by", p.approved_by ?? "—"],
                ]} />
                <div><div className="mb-1 font-semibold text-slate-600">Business terms</div><TagList items={(p.spec.business_terms ?? []).map((t: any) => `${t.name} v${t.version}`)} /></div>
                <div><div className="mb-1 font-semibold text-slate-600">Validation</div><ul className="list-disc pl-4 text-slate-600">{(p.spec.validation ?? []).map((x: string) => <li key={x}>{x}</li>)}</ul></div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Pinned versions</CardTitle></CardHeader>
              <CardContent className="space-y-1 text-xs">
                {(["capabilities", "playbooks", "metrics", "queries", "glossary_terms", "policies", "output_schemas"] as const).map((k) =>
                  v[k] && Object.keys(v[k]).length ? (
                    <div key={k}><span className="font-semibold text-slate-600">{k.replace("_", " ")}: </span>{Object.entries(v[k]).map(([a, b]) => `${a} v${b}`).join(", ")}</div>
                  ) : null,
                )}
                {v.ontology && <div><span className="font-semibold text-slate-600">ontology: </span><span className="font-mono">{v.ontology}</span></div>}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>History</CardTitle></CardHeader>
              <CardContent className="space-y-1 text-xs">
                {p.history.map((h, i) => (
                  <div key={i} className="flex gap-2"><span className="w-32 shrink-0 text-slate-400">{formatDateTime(h.at)}</span><StatusBadge status={h.to} /><span className="text-slate-600">{h.actor}{h.note ? `: ${h.note}` : ""}</span></div>
                ))}
                {(p.revisions ?? []).map((r) => <Link key={r.id} className="block text-blue-700 hover:underline" to={`/plans/${r.id}`}>Revision r{r.revision} ({r.status})</Link>)}
              </CardContent>
            </Card>
          </div>
        </div>
      </PageBody>
    </>
  );
}
