import * as React from "react";
import { Link } from "react-router-dom";
import { ArrowLeft, GitBranch } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { useAudit, useGaps, useObservations, useReviewQueue } from "@shared/hooks/studio";
import { Badge, Button, Card, CardContent, Input, NativeSelect, Tabs, TabsContent, TabsList, TabsTrigger } from "@shared/components/ui";
import { DataTable, EmptyState, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { formatDateTime, timeAgo } from "@shared/lib/utils";
import { IdentityPicker } from "./IdentityPicker";
import { AppLink } from "@shared/lib/apps";

function ReviewButtons({ path, statuses, current }: { path: string; statuses: string[]; current: string }) {
  const [note, setNote] = React.useState("");
  const m = useApiMutation((status: string) => api.post(path, { status, note }), { invalidate: [["studio"]], success: "Review recorded" });
  return (
    <div className="flex items-center gap-1">
      <Input className="h-7 w-40 text-xs" placeholder="Note" value={note} onChange={(e) => setNote(e.target.value)} />
      <NativeSelect className="h-7 w-28 text-xs" value={current} onChange={(e) => m.mutate(e.target.value)}>
        {statuses.map((s) => <option key={s} value={s}>{s}</option>)}
      </NativeSelect>
    </div>
  );
}

export default function GovernancePage() {
  const queue = useReviewQueue();
  const [auditKind, setAuditKind] = React.useState("");
  const audit = useAudit(`?limit=200${auditKind ? `&kind=${auditKind}` : ""}`);
  const gaps = useGaps();
  const obs = useObservations();
  return (
    <>
      <PageHeader
        icon={<GitBranch className="size-4" />}
        title="Governance"
        description={<span className="flex items-center gap-2"><Link to="/admin" className="inline-flex items-center gap-1 text-blue-700 hover:underline"><ArrowLeft className="size-3" /> Admin</Link> Approvals, audit trail, capability gaps and what evaluation and analysts flagged.</span>}
        actions={<IdentityPicker />}
      />
      <PageBody>
        <Tabs defaultValue="queue">
          <TabsList>
            <TabsTrigger value="queue">Review queue ({queue.data?.length ?? 0})</TabsTrigger>
            <TabsTrigger value="gaps">Capability gaps ({gaps.data?.filter((g) => g.status === "open").length ?? 0})</TabsTrigger>
            <TabsTrigger value="observations">Agent observations ({obs.data?.filter((o) => o.status === "open").length ?? 0})</TabsTrigger>
            <TabsTrigger value="audit">Audit trail</TabsTrigger>
          </TabsList>
          <TabsContent value="queue" className="space-y-2">
            {!queue.data?.length && <EmptyState title="Nothing waiting for review" description="Submitted drafts appear here for an approver." />}
            {(queue.data ?? []).map((a) => (
              <Card key={a.id}>
                <CardContent className="space-y-2 pt-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="secondary">{a.label ?? a.kind}</Badge>
                    <Link className="font-medium text-blue-700 hover:underline" to={`/admin/studio/${a.kind}/${encodeURIComponent(a.key)}`}>{a.name}</Link>
                    <span className="text-xs text-slate-500">v{a.version}{a.published_version ? ` (live v${a.published_version})` : " (new)"}</span>
                    <StatusBadge status={a.status} />
                    <span className="text-xs text-slate-500">by {a.created_by} · {timeAgo(a.updated_at)}</span>
                    {a.change_note && <span className="text-xs italic text-slate-500">“{a.change_note}”</span>}
                  </div>
                  {a.changes?.length ? (
                    <DataTable columns={["field", "before", "after"]} rows={a.changes.map((c) => ({ field: c.field, before: JSON.stringify(c.before)?.slice(0, 160), after: JSON.stringify(c.after)?.slice(0, 160) }))} maxRows={12} />
                  ) : null}
                </CardContent>
              </Card>
            ))}
          </TabsContent>
          <TabsContent value="gaps">
            <p className="mb-2 text-xs text-slate-600">Questions the agent declined because no governed definition covers them. Add a metric, glossary term or capability, then mark the gap resolved.</p>
            {!gaps.data?.length ? <EmptyState title="No capability gaps recorded" /> : (
              <div className="space-y-2">
                {gaps.data.map((g) => (
                  <Card key={g.id}>
                    <CardContent className="flex flex-wrap items-center gap-3 pt-4 text-xs">
                      <StatusBadge status={g.status} />
                      <span className="min-w-0 flex-1 font-medium text-slate-800">{g.question}</span>
                      <span className="text-slate-500">{g.missing?.reason}{g.missing?.measure ? ` ('${g.missing.measure}')` : ""}</span>
                      <span className="text-slate-500">×{g.occurrences}</span>
                      {g.investigation_id && <AppLink className="text-blue-700 hover:underline" to={`/investigations/${g.investigation_id}`}>investigation</AppLink>}
                      <ReviewButtons path={`/api/studio/gaps/${g.id}/review`} statuses={["open", "accepted", "rejected", "resolved"]} current={g.status} />
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </TabsContent>
          <TabsContent value="observations">
            <p className="mb-2 text-xs text-slate-600">Failed evaluation checks and negative analyst feedback. These are suggestions for SMEs; nothing changes until someone edits and publishes a definition.</p>
            {!obs.data?.length ? <EmptyState title="No observations" /> : (
              <div className="space-y-2">
                {obs.data.map((o) => (
                  <Card key={o.id}>
                    <CardContent className="flex flex-wrap items-center gap-3 pt-4 text-xs">
                      <StatusBadge status={o.status} />
                      <Badge variant="outline">{o.kind.replace(/_/g, " ")}</Badge>
                      <Badge variant="secondary">{o.source}</Badge>
                      <span className="min-w-0 flex-1 text-slate-700">{o.details?.check ?? o.details?.comment ?? o.details?.insight ?? ""}{o.details?.question ? ` · “${o.details.question}”` : ""}</span>
                      {o.target_key && <span className="font-mono text-slate-500">{o.target_key}</span>}
                      <span className="text-slate-400">{timeAgo(o.created_at)}</span>
                      <ReviewButtons path={`/api/studio/observations/${o.id}/review`} statuses={["open", "reviewed", "actioned", "dismissed"]} current={o.status} />
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </TabsContent>
          <TabsContent value="audit" className="space-y-2">
            <NativeSelect className="w-56" value={auditKind} onChange={(e) => setAuditKind(e.target.value)}>
              <option value="">All kinds</option>
              {["glossary_term", "metric", "query_template", "data_source", "policy", "output_schema", "eval_case", "capability_revision", "playbook_revision",
                "capability", "playbook", "ontology_entity", "ontology_relationship", "capability_gap", "eval_run"].map((k) => <option key={k} value={k}>{k.replace(/_/g, " ")}</option>)}
            </NativeSelect>
            <DataTable columns={["at", "actor", "role", "action", "kind", "key", "version", "details"]}
              rows={(audit.data ?? []).map((e) => ({ ...e, at: formatDateTime(e.at), details: Object.keys(e.details ?? {}).length ? JSON.stringify(e.details).slice(0, 200) : "" }))} maxRows={200} />
            <Button size="sm" variant="ghost" onClick={() => audit.refetch()}>Refresh</Button>
          </TabsContent>
        </Tabs>
      </PageBody>
    </>
  );
}
