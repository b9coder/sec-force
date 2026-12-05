import * as React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Eye, Pencil, Play, RotateCcw, Send, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@shared/services/api";
import { useApiMutation, useJob } from "@shared/hooks/queries";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Switch } from "@shared/components/ui";
import { DomainBadge, EmptyState, ErrorState, KeyValue, Loading, PageBody, PageHeader, Spinner, StatusBadge, TagList } from "@shared/components/common";
import { cn, formatDateTime, msToHuman, timeAgo } from "@shared/lib/utils";
import { JobForm } from "./JobForm";
import { EmailFrame, EmailPreviewDialog, TestEmailDialog } from "./EmailPreview";
import { AppLink } from "@shared/lib/apps";

export default function JobDetailPage() {
  const { id } = useParams();
  const jobId = Number(id);
  const nav = useNavigate();
  const q = useJob(jobId);
  const [editing, setEditing] = React.useState(false);
  const [testOpen, setTestOpen] = React.useState(false);
  const [sel, setSel] = React.useState<number | null>(null);
  const [preview, setPreview] = React.useState<{ html: string; subject: string } | null>(null);
  const [emailId, setEmailId] = React.useState<number | null>(null);
  const [previewing, setPreviewing] = React.useState(false);
  const run = useApiMutation(() => api.post<{ run_id: number }>(`/api/jobs/${jobId}/run`), { invalidate: [["job", jobId as any], ["jobs"]], success: "Run queued", onSuccess: (r) => setSel(r.run_id) });
  const retry = useApiMutation((rid: number) => api.post<{ run_id: number }>(`/api/jobs/runs/${rid}/retry`), { invalidate: [["jobs"], ["job", jobId as any]], success: "Retry queued", onSuccess: (r) => setSel(r.run_id) });
  const toggle = useApiMutation(() => api.post(`/api/jobs/${jobId}/toggle`), { invalidate: [["jobs"]], onSuccess: () => q.refetch() });
  const del = useApiMutation(() => api.del(`/api/jobs/${jobId}`), { invalidate: [["jobs"]], success: "Job deleted", onSuccess: () => nav("/jobs") });

  async function previewEmail() {
    setPreviewing(true);
    try {
      setPreview(await api.post<{ html: string; subject: string }>(`/api/jobs/${jobId}/preview-email`));
    } catch (e: any) {
      toast.error(e.message);
    } finally {
      setPreviewing(false);
    }
  }

  const j = q.data;
  if (q.isLoading) return <PageBody><Loading rows={6} /></PageBody>;
  if (q.error || !j) return <PageBody><ErrorState error={q.error ?? "Not found"} /></PageBody>;
  const runs = j.runs ?? [];
  const selected = runs.find((r) => r.id === sel) ?? runs[0];

  return (
    <>
      <PageHeader
        title={j.name}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/jobs" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Scheduled jobs</Link>
            <DomainBadge domain={j.domain} />
            <span>{j.schedule_description}</span>
            <StatusBadge status={j.enabled ? "active" : "inactive"} />
          </span>
        }
        actions={
          <>
            <div className="mr-1 flex items-center gap-2 text-xs text-slate-600"><Switch checked={j.enabled} onCheckedChange={() => toggle.mutate(undefined)} /> Enabled</div>
            <Button variant="outline" onClick={previewEmail} disabled={previewing}>{previewing ? <Spinner /> : <Eye />} Preview email</Button>
            <Button variant="outline" onClick={() => setTestOpen(true)}><Send /> Test email</Button>
            <Button variant="outline" onClick={() => setEditing(true)}><Pencil /> Edit</Button>
            <Button onClick={() => run.mutate(undefined)} disabled={run.isPending}><Play /> Run now</Button>
            <Button variant="ghost" className="text-red-600" onClick={() => window.confirm("Delete this job and its run history?") && del.mutate(undefined)}><Trash2 /></Button>
          </>
        }
      />
      <PageBody>
        <div className="grid gap-4 lg:grid-cols-3">
          <Card className="lg:col-span-1">
            <CardHeader><CardTitle>Configuration</CardTitle></CardHeader>
            <CardContent>
              <KeyValue items={[
                ["Description", j.description || "—"],
                ["Capabilities", j.capability_ids.length ? <div className="flex flex-wrap gap-1">{j.capability_ids.map((c) => <AppLink key={c} to={`/admin/catalog/${c}`}><Badge variant="blue">{c}</Badge></AppLink>)}</div> : "Autonomous discovery (top signals)"],
                ["Scope", j.scope?.entity_ids?.length ? j.scope.entity_ids.join(", ") : "All entities"],
                ["Lookback", `${j.lookback_days} days`],
                ["Time zone", j.timezone],
                ["Next run", j.enabled && j.next_run_at ? `${formatDateTime(j.next_run_at)} (${timeAgo(j.next_run_at)})` : "—"],
                ["Recipients", <TagList items={j.recipients} variant="outline" />],
                ["Format", j.output_format],
              ]} />
            </CardContent>
          </Card>
          <Card className="lg:col-span-2">
            <CardHeader><CardTitle>Run history ({runs.length})</CardTitle></CardHeader>
            <CardContent>
              {runs.length === 0 ? (
                <EmptyState title="Never run" description="Use Run now to execute the job immediately." action={<Button onClick={() => run.mutate(undefined)}><Play /> Run now</Button>} />
              ) : (
                <div className="grid gap-3 md:grid-cols-[minmax(0,260px)_minmax(0,1fr)]">
                  <div className="max-h-[420px] space-y-1 overflow-y-auto">
                    {runs.map((r) => (
                      <button key={r.id} onClick={() => setSel(r.id)} className={cn("w-full rounded-md border px-2.5 py-2 text-left text-xs", selected?.id === r.id ? "border-blue-300 bg-blue-50" : "hover:bg-slate-50")}>
                        <div className="flex items-center gap-2"><span className="font-medium">Run #{r.id}</span><StatusBadge status={r.status} /><span className="ml-auto text-muted-foreground">{r.trigger}</span></div>
                        <div className="mt-0.5 text-muted-foreground">{formatDateTime(r.started_at)} · {msToHuman(r.duration_ms)} · {r.signals_found} signals</div>
                      </button>
                    ))}
                  </div>
                  {selected && (
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <StatusBadge status={selected.status} />
                        {selected.investigation_id && <Link to={`/investigations/${selected.investigation_id}`}><Button size="sm" variant="outline">Open investigation</Button></Link>}
                        {selected.email_id && <Button size="sm" variant="outline" onClick={() => setEmailId(selected.email_id)}><Eye /> Sent email</Button>}
                        {selected.status === "failed" && <Button size="sm" onClick={() => retry.mutate(selected.id)}><RotateCcw /> Retry</Button>}
                        {selected.retry_of && <span className="text-muted-foreground">retry of #{selected.retry_of}</span>}
                      </div>
                      {selected.error && <div className="rounded-md border border-red-200 bg-red-50 p-2 text-xs text-red-800">{selected.error}</div>}
                      <div className="max-h-[360px] overflow-y-auto rounded-md border bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-200">
                        {selected.logs.map((l, i) => (
                          <div key={i}><span className="text-slate-500">{l.at.slice(11, 19)}</span> {l.message}</div>
                        ))}
                        {["queued", "running"].includes(selected.status) && <div className="text-blue-300">…</div>}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
        {preview && (
          <Card>
            <CardHeader>
              <div><CardTitle>Email preview</CardTitle><p className="text-xs text-muted-foreground">Subject: {preview.subject}. Rendered from the latest successful run; nothing was sent.</p></div>
              <Button size="sm" variant="ghost" onClick={() => setPreview(null)}>Close</Button>
            </CardHeader>
            <CardContent><EmailFrame html={preview.html} /></CardContent>
          </Card>
        )}
      </PageBody>
      <JobForm open={editing} onOpenChange={setEditing} job={j} />
      <TestEmailDialog open={testOpen} onOpenChange={setTestOpen} defaultRecipients={j.recipients} />
      <EmailPreviewDialog open={!!emailId} onOpenChange={(v) => !v && setEmailId(null)} title="Email sent by this run" src={emailId ? `/api/email/${emailId}/preview` : undefined} />
    </>
  );
}
