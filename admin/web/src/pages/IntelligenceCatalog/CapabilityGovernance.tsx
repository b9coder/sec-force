import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "@shared/services/api";
import type { Capability, StudioItem } from "@shared/types";
import { Card, CardContent, CardHeader, CardTitle } from "@shared/components/ui";
import { DataTable, KeyValue, Loading, StatusBadge, TagList } from "@shared/components/common";
import { formatDateTime } from "@shared/lib/utils";
import { appHref } from "@shared/lib/apps";

interface Usage {
  runs: number;
  insights: number;
  recent: { investigation_id: string; question: string; mode: string; status: string; started_at: string | null }[];
  depends_on: { playbook: string | null; entities: string[]; relationships: string[]; metrics: { key: string; published_version: number | null }[]; output_schema: string | null; follow_ups: string[] };
  used_by: { jobs: { id: number; name: string }[]; follow_up_of: string[] };
  revisions: StudioItem[];
}

export function CapabilityGovernance({ id, capability: c }: { id: string; capability: Capability }) {
  const q = useQuery({ queryKey: ["capability-usage", id], queryFn: () => api.get<Usage>(`/api/capabilities/${id}/usage`) });
  if (q.isLoading || !q.data) return <Loading rows={4} />;
  const u = q.data;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader><CardTitle>Governance</CardTitle></CardHeader>
        <CardContent className="space-y-3 text-xs">
          <KeyValue items={[
            ["Approval status", <StatusBadge key="s" status={c.approval_status ?? "published"} />],
            ["Owner", c.owner || "—"],
            ["Category", c.category ?? "—"],
            ["Output schema", c.output_schema ?? "—"],
            ["Python", c.python_requirements?.needed ? `yes: ${c.python_requirements.purpose ?? ""}` : "no"],
          ]} />
          <div><div className="mb-1 font-semibold text-slate-600">Evidence requirements</div><TagList items={c.evidence_requirements ?? []} /></div>
          <div><div className="mb-1 font-semibold text-slate-600">Validation criteria</div><TagList items={c.validation_criteria ?? []} /></div>
          <div>
            <div className="mb-1 font-semibold text-slate-600">Revisions</div>
            {u.revisions.length ? u.revisions.map((r) => (
              <Link key={r.version} to={`/admin/studio/capability_revision/${id}`} className="flex items-center gap-2 py-0.5 hover:underline">
                <span>v{r.version}</span><StatusBadge status={r.status} /><span className="text-slate-500">{r.change_note}</span>
              </Link>
            )) : <span className="text-slate-500">No revisions yet. Edits to this published capability become reviewable revisions.</span>}
          </div>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Dependencies</CardTitle></CardHeader>
        <CardContent className="space-y-2 text-xs">
          <KeyValue items={[["Playbook", u.depends_on.playbook ? <Link key="p" className="text-blue-700 hover:underline" to={`/admin/playbooks/${u.depends_on.playbook}`}>{u.depends_on.playbook}</Link> : "—"]]} />
          <div><div className="mb-1 font-semibold text-slate-600">Entities</div><TagList items={u.depends_on.entities} /></div>
          <div><div className="mb-1 font-semibold text-slate-600">Relationships</div><TagList items={u.depends_on.relationships} /></div>
          <div><div className="mb-1 font-semibold text-slate-600">Registered metrics</div><TagList items={u.depends_on.metrics.map((m) => `${m.key}${m.published_version ? ` v${m.published_version}` : " (unpublished!)"}`)} /></div>
          <div><div className="mb-1 font-semibold text-slate-600">Follow-ups</div><TagList items={u.depends_on.follow_ups} /></div>
          <div><div className="mb-1 font-semibold text-slate-600">Used by</div><TagList items={[...u.used_by.jobs.map((j) => `job: ${j.name}`), ...u.used_by.follow_up_of.map((x) => `follow-up of ${x}`)]} /></div>
        </CardContent>
      </Card>
      <Card className="lg:col-span-2">
        <CardHeader><CardTitle>Usage history: {u.runs} investigation(s), {u.insights} insight(s)</CardTitle></CardHeader>
        <CardContent>
          <DataTable columns={["started_at", "mode", "status", "question"]} rows={u.recent.map((r) => ({ ...r, started_at: formatDateTime(r.started_at) }))}
            onRowClick={(r) => window.location.assign(appHref(`/investigations/${u.recent.find((x) => x.question === r.question)?.investigation_id}`))} />
        </CardContent>
      </Card>
    </div>
  );
}
