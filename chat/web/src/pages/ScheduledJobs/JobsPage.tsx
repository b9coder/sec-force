import * as React from "react";
import { useNavigate } from "react-router-dom";
import { CalendarClock, Eye, Mail, Play, Plus, Send } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation, useJobs, useOutbox } from "@shared/hooks/queries";
import { Badge, Button, Card, Switch, Table, TBody, TD, TH, THead, TR, Tabs, TabsContent, TabsList, TabsTrigger } from "@shared/components/ui";
import { DomainBadge, EmptyState, PageBody, PageHeader, QueryState, StatusBadge } from "@shared/components/common";
import { formatDateTime, timeAgo } from "@shared/lib/utils";
import { JobForm } from "./JobForm";
import { EmailPreviewDialog, TestEmailDialog } from "./EmailPreview";

export default function JobsPage() {
  const jobs = useJobs();
  const outbox = useOutbox();
  const nav = useNavigate();
  const [creating, setCreating] = React.useState(false);
  const [testOpen, setTestOpen] = React.useState(false);
  const [preview, setPreview] = React.useState<{ id: number; subject: string } | null>(null);
  const run = useApiMutation((id: number) => api.post(`/api/jobs/${id}/run`), { invalidate: [["jobs"], ["outbox"]], success: "Run queued. Results appear in a few seconds." });
  const toggle = useApiMutation((id: number) => api.post(`/api/jobs/${id}/toggle`), { invalidate: [["jobs"]] });

  return (
    <>
      <PageHeader
        icon={<CalendarClock className="size-4" />}
        title="Scheduled Jobs"
        description="Recurring intelligence runs that analyse data on a schedule and email an HTML report of the findings."
        actions={
          <>
            <Button variant="outline" onClick={() => setTestOpen(true)}><Send /> Test email</Button>
            <Button onClick={() => setCreating(true)}><Plus /> New job</Button>
          </>
        }
      />
      <PageBody>
        <Tabs defaultValue="jobs">
          <TabsList>
            <TabsTrigger value="jobs">Jobs ({jobs.data?.length ?? 0})</TabsTrigger>
            <TabsTrigger value="outbox">Email outbox ({outbox.data?.length ?? 0})</TabsTrigger>
          </TabsList>
          <TabsContent value="jobs">
            <QueryState q={jobs}>
              {jobs.data?.length === 0 ? (
                <EmptyState icon={<CalendarClock className="size-7" />} title="No scheduled jobs" description="Create a weekly report for a domain, pick capabilities and recipients." action={<Button onClick={() => setCreating(true)}><Plus /> New job</Button>} />
              ) : (
                <Card className="overflow-hidden">
                  <Table>
                    <THead><TR><TH>Job</TH><TH>Domain</TH><TH>Schedule</TH><TH>Recipients</TH><TH>Last run</TH><TH>Next run</TH><TH>Enabled</TH><TH /></TR></THead>
                    <TBody>
                      {(jobs.data ?? []).map((j) => (
                        <TR key={j.id} className="cursor-pointer" onClick={() => nav(`/jobs/${j.id}`)}>
                          <TD><div className="font-medium text-slate-800">{j.name}</div><div className="text-[11px] text-muted-foreground">{j.capability_ids.length ? j.capability_ids.join(", ") : "Autonomous discovery"}</div></TD>
                          <TD><DomainBadge domain={j.domain} /></TD>
                          <TD className="text-xs">{j.schedule_description}</TD>
                          <TD className="text-xs">{j.recipients.length}</TD>
                          <TD className="text-xs"><div className="flex items-center gap-1.5"><StatusBadge status={j.last_run?.status ?? j.last_status} />{j.last_run_at ? timeAgo(j.last_run_at) : ""}</div>{j.last_run?.signals_found ? <div className="text-[11px] text-muted-foreground">{j.last_run.signals_found} signals</div> : null}</TD>
                          <TD className="text-xs">{j.enabled && j.next_run_at ? <>{formatDateTime(j.next_run_at)}<div className="text-[11px] text-muted-foreground">{timeAgo(j.next_run_at)}</div></> : "—"}</TD>
                          <TD onClick={(e) => e.stopPropagation()}><Switch checked={j.enabled} onCheckedChange={() => toggle.mutate(j.id)} /></TD>
                          <TD onClick={(e) => e.stopPropagation()}><Button size="sm" variant="outline" onClick={() => run.mutate(j.id)}><Play /> Run now</Button></TD>
                        </TR>
                      ))}
                    </TBody>
                  </Table>
                </Card>
              )}
            </QueryState>
          </TabsContent>
          <TabsContent value="outbox">
            <QueryState q={outbox}>
              {outbox.data?.length === 0 ? (
                <EmptyState icon={<Mail className="size-7" />} title="Outbox is empty" description="Emails sent by jobs and test emails appear here." />
              ) : (
                <Card className="overflow-hidden">
                  <Table>
                    <THead><TR><TH>Subject</TH><TH>Recipients</TH><TH>Mode</TH><TH>Status</TH><TH>Created</TH><TH /></TR></THead>
                    <TBody>
                      {(outbox.data ?? []).map((m) => (
                        <TR key={m.id}>
                          <TD><div className="font-medium text-slate-800">{m.subject}</div>{m.is_test && <Badge variant="amber">test</Badge>}{m.error && <div className="text-[11px] text-red-700">{m.error}</div>}</TD>
                          <TD className="max-w-[240px] truncate text-xs">{m.recipients.join(", ")}</TD>
                          <TD><Badge variant={m.mode === "dev" ? "secondary" : "blue"}>{m.mode}</Badge></TD>
                          <TD><StatusBadge status={m.status} /></TD>
                          <TD className="text-xs">{formatDateTime(m.created_at)}</TD>
                          <TD><Button size="sm" variant="ghost" onClick={() => setPreview({ id: m.id, subject: m.subject })}><Eye /> View</Button></TD>
                        </TR>
                      ))}
                    </TBody>
                  </Table>
                </Card>
              )}
            </QueryState>
          </TabsContent>
        </Tabs>
      </PageBody>
      <JobForm open={creating} onOpenChange={setCreating} onSaved={(j) => nav(`/jobs/${j.id}`)} />
      <TestEmailDialog open={testOpen} onOpenChange={setTestOpen} />
      <EmailPreviewDialog open={!!preview} onOpenChange={(v) => !v && setPreview(null)} title={preview?.subject ?? ""} src={preview ? `/api/email/${preview.id}/preview` : undefined} />
    </>
  );
}
