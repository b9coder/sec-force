import * as React from "react";
import { Link, useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowLeft, Check, ChevronRight, Database, X } from "lucide-react";
import { useInvestigation } from "@shared/hooks/queries";
import { Badge, Card, CardContent, CardHeader, CardTitle, Tabs, TabsContent, TabsList, TabsTrigger } from "@shared/components/ui";
import { DomainBadge, EmptyState, ErrorState, KeyValue, Loading, PageBody, PageHeader, SqlBlock, StatusBadge } from "@shared/components/common";
import { InsightList } from "@shared/components/insights/InsightCard";
import { ExecutionTrailPanel } from "@shared/components/analysis/ExecutionTrail";
import { cn, formatDateTime, msToHuman } from "@shared/lib/utils";
import type { TraceStep } from "@shared/types";

export default function InvestigationDetailPage() {
  const { id } = useParams();
  const q = useInvestigation(id);
  const inv = q.data;
  if (q.isLoading) return <PageBody><Loading rows={6} /></PageBody>;
  if (q.error || !inv) return <PageBody><ErrorState error={q.error ?? "Not found"} /></PageBody>;
  const insights = inv.insights ?? [];
  return (
    <>
      <PageHeader
        title={inv.question}
        description={
          <span className="flex flex-wrap items-center gap-2">
            <Link to="/investigations" className="inline-flex items-center gap-1 text-blue-700 hover:underline">
              <ArrowLeft className="size-3" /> Investigations
            </Link>
            <span className="font-mono text-[11px]">{inv.id}</span>
            <StatusBadge status={inv.status} />
            <Badge variant="outline">{inv.mode}</Badge>
            {(inv.domains ?? []).map((d) => (
              <DomainBadge key={d} domain={d} />
            ))}
          </span>
        }
      />
      <PageBody>
        <div className="grid gap-3 sm:grid-cols-5">
          <Mini label="Findings" value={insights.length} />
          <Mini label="Governed queries" value={inv.query_count} />
          <Mini label="Duration" value={msToHuman(inv.duration_ms)} />
          <Mini label="LLM provider" value={inv.llm_provider} />
          <Mini label="Started" value={formatDateTime(inv.started_at)} />
        </div>
        <Tabs defaultValue={inv.has_trail ? "trail-full" : "findings"}>
          <TabsList>
            {inv.has_trail && <TabsTrigger value="trail-full">Execution trail</TabsTrigger>}
            <TabsTrigger value="findings">Findings ({insights.length})</TabsTrigger>
            <TabsTrigger value="trace">Agent trace ({inv.steps?.length ?? 0})</TabsTrigger>
            <TabsTrigger value="queries">Queries ({inv.queries?.length ?? 0})</TabsTrigger>
            <TabsTrigger value="context">Plan & context</TabsTrigger>
          </TabsList>
          {inv.has_trail && (
            <TabsContent value="trail-full">
              <Card>
                <CardContent className="pt-4">
                  <ExecutionTrailPanel investigationId={inv.id} />
                </CardContent>
              </Card>
            </TabsContent>
          )}
          <TabsContent value="findings" className="space-y-3">
            {inv.summary && (
              <Card>
                <CardContent className="prose-chat pt-3 text-[13.5px] text-slate-700">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{inv.summary}</ReactMarkdown>
                </CardContent>
              </Card>
            )}
            {insights.length ? <InsightList insights={insights} expandFirst /> : <EmptyState title="No findings" description="This investigation produced no signals above the thresholds." />}
          </TabsContent>
          <TabsContent value="trace">
            <Card>
              <CardContent className="pt-4">
                <ol className="relative space-y-0">
                  {(inv.steps ?? []).map((s, k) => (
                    <TraceRow key={k} step={s} last={k === (inv.steps?.length ?? 0) - 1} />
                  ))}
                </ol>
              </CardContent>
            </Card>
          </TabsContent>
          <TabsContent value="queries" className="space-y-2">
            <p className="text-xs text-muted-foreground">Every statement was validated (single read-only SELECT, allowlisted tables and columns), executed under a read-only role with a timeout and row limit.</p>
            {(inv.queries ?? []).map((qq, k) => (
              <div key={k}>
                <SqlBlock
                  sql={qq.sql}
                  title={`${k + 1}. ${qq.purpose}`}
                  meta={
                    <span className={cn(qq.status !== "ok" && "text-red-400")}>
                      {qq.status} · {qq.rows ?? 0} rows · {qq.duration_ms ?? 0} ms
                    </span>
                  }
                  maxHeight={180}
                />
                {qq.errors?.length ? <p className="mt-1 text-xs text-red-700">{qq.errors.join("; ")}</p> : null}
              </div>
            ))}
          </TabsContent>
          <TabsContent value="context">
            <div className="grid gap-4 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle>Resolved context</CardTitle>
                </CardHeader>
                <CardContent>
                  <KeyValue
                    items={[
                      ["Initiated by", inv.initiated_by],
                      ["Entities", (inv.entities ?? []).map((e) => e.name).join(", ") || "—"],
                      ["Relationships", (inv.relationships ?? []).join(", ") || "—"],
                      ["Capabilities", (inv.capabilities ?? []).map((c) => `${c.id} ${c.name}`).join(", ") || "—"],
                      ["Conversation", inv.conversation_id ? <Link className="text-blue-700 hover:underline" to={`/chat/${inv.conversation_id}`}>Open chat</Link> : "—"],
                      ["Scheduled job", inv.job_id ? <Link className="text-blue-700 hover:underline" to={`/jobs/${inv.job_id}`}>Job #{inv.job_id}</Link> : "—"],
                      ["Finished", formatDateTime(inv.finished_at)],
                    ]}
                  />
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle>Execution plan</CardTitle>
                </CardHeader>
                <CardContent>
                  <pre className="max-h-80 overflow-auto rounded-md bg-slate-50 p-3 text-[11.5px]">{JSON.stringify(inv.plan ?? {}, null, 2)}</pre>
                  {(inv.errors?.length ?? 0) > 0 && (
                    <div className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-2 text-xs text-amber-900">
                      <div className="font-medium">Errors</div>
                      <ul className="list-disc pl-4">
                        {inv.errors!.map((e, k) => (
                          <li key={k}>{e}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          </TabsContent>
        </Tabs>
      </PageBody>
    </>
  );
}

function Mini({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-lg border bg-white px-3 py-2">
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className="truncate text-[15px] font-semibold text-slate-900">{value}</div>
    </div>
  );
}

function TraceRow({ step, last }: { step: TraceStep; last: boolean }) {
  const [open, setOpen] = React.useState(false);
  const hasDetails = step.details && Object.keys(step.details).length > 0;
  const ok = step.status === "ok";
  return (
    <li className="relative flex gap-3 pb-3">
      {!last && <span className="absolute top-6 left-[11px] h-full w-px bg-slate-200" />}
      <span className={cn("z-10 grid size-6 shrink-0 place-items-center rounded-full border-2 bg-white", ok ? "border-green-500 text-green-600" : step.status === "error" ? "border-red-500 text-red-600" : "border-slate-300 text-slate-500")}>
        {ok ? <Check className="size-3" /> : step.status === "error" ? <X className="size-3" /> : <span className="size-1.5 rounded-full bg-slate-400" />}
      </span>
      <div className="min-w-0 flex-1">
        <button className="flex w-full items-center gap-2 text-left" onClick={() => hasDetails && setOpen(!open)}>
          <span className="text-[11px] text-slate-400">{step.seq}</span>
          <span className="text-[13px] font-medium text-slate-800">{step.title}</span>
          <span className="font-mono text-[10.5px] text-slate-400">{step.node}</span>
          {step.status !== "ok" && <StatusBadge status={step.status} />}
          <span className="ml-auto flex items-center gap-2 text-[11px] text-muted-foreground">
            {step.queries ? (
              <span className="inline-flex items-center gap-1">
                <Database className="size-3" />
                {step.queries}
              </span>
            ) : null}
            {msToHuman(step.duration_ms)}
            {hasDetails && <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />}
          </span>
        </button>
        {step.summary && <p className="mt-0.5 text-xs text-slate-600">{step.summary}</p>}
        {open && <pre className="mt-2 max-h-72 overflow-auto rounded-md bg-slate-50 p-2.5 text-[11px] text-slate-700">{JSON.stringify(step.details, null, 2)}</pre>}
      </div>
    </li>
  );
}
