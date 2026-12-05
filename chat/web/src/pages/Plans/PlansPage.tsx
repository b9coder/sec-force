import * as React from "react";
import { Link } from "react-router-dom";
import { ListChecks } from "lucide-react";
import { usePlans } from "@shared/hooks/studio";
import { Badge, NativeSelect, Table, TBody, TD, TH, THead, TR } from "@shared/components/ui";
import { EmptyState, ErrorState, Loading, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { timeAgo } from "@shared/lib/utils";

export default function PlansPage() {
  const [status, setStatus] = React.useState("");
  const [category, setCategory] = React.useState("");
  const params = new URLSearchParams({ ...(status ? { status } : {}), ...(category ? { category } : {}) }).toString();
  const q = usePlans(params ? `?${params}` : "");
  return (
    <>
      <PageHeader icon={<ListChecks className="size-4" />} title="Analysis plans"
        description="Every question becomes a persisted, versioned plan. Inspect, approve, revise, retry failed steps and resume." />
      <PageBody className="space-y-3">
        <div className="flex gap-2">
          <NativeSelect className="w-48" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Any status</option>
            {["draft", "awaiting_approval", "approved", "running", "completed", "failed", "cancelled"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
          </NativeSelect>
          <NativeSelect className="w-48" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">Any request type</option>
            {["retrieval", "descriptive", "diagnostic", "discovery", "unsupported"].map((s) => <option key={s} value={s}>{s}</option>)}
          </NativeSelect>
        </div>
        {q.isLoading ? <Loading rows={6} /> : q.error ? <ErrorState error={q.error} /> : !q.data?.length ? <EmptyState title="No plans yet" description="Ask a question in Chat." /> : (
          <Table>
            <THead><TR><TH>Question</TH><TH>Type</TH><TH>Status</TH><TH>Steps</TH><TH>Revision</TH><TH>Created</TH></TR></THead>
            <TBody>
              {q.data.map((p) => (
                <TR key={p.id}>
                  <TD className="max-w-xl"><Link className="text-blue-700 hover:underline" to={`/plans/${p.id}`}>{p.question || p.objective}</Link></TD>
                  <TD><Badge variant="secondary">{p.category}</Badge> <span className="text-[11px] text-slate-500">{p.complexity}</span></TD>
                  <TD><StatusBadge status={p.status} /></TD>
                  <TD className="text-xs text-slate-600">{Object.entries(p.step_counts ?? {}).map(([k, v]) => `${v} ${k}`).join(" · ")}</TD>
                  <TD className="text-xs">{p.revision > 1 ? `r${p.revision}` : ""}</TD>
                  <TD className="text-xs text-slate-500">{timeAgo(p.created_at)}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        )}
      </PageBody>
    </>
  );
}
