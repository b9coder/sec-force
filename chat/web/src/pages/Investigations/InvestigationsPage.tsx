import * as React from "react";
import { useNavigate } from "react-router-dom";
import { Search } from "lucide-react";
import { useDomains, useInvestigations } from "@shared/hooks/queries";
import { Badge, Card, Input, NativeSelect, Table, TBody, TD, TH, THead, TR } from "@shared/components/ui";
import { DomainBadge, EmptyState, PageBody, PageHeader, QueryState, StatusBadge } from "@shared/components/common";
import { formatDateTime, msToHuman } from "@shared/lib/utils";

export default function InvestigationsPage() {
  const [mode, setMode] = React.useState("");
  const [status, setStatus] = React.useState("");
  const [domain, setDomain] = React.useState("");
  const [text, setText] = React.useState("");
  const params = new URLSearchParams(Object.entries({ mode, status, domain }).filter(([, v]) => v)).toString();
  const q = useInvestigations(params ? `?${params}` : "");
  const domains = useDomains();
  const nav = useNavigate();
  const rows = (q.data ?? []).filter((i) => !text || i.question.toLowerCase().includes(text.toLowerCase()) || i.id.includes(text));

  return (
    <>
      <PageHeader
        icon={<Search className="size-4" />}
        title="Investigations"
        description="Every chat question, discovery run and scheduled job is recorded with its plan, agent trace, governed queries and findings."
      />
      <PageBody>
        <div className="flex flex-wrap gap-2">
          <Input placeholder="Search question or id…" value={text} onChange={(e) => setText(e.target.value)} className="w-72" />
          <NativeSelect value={mode} onChange={(e) => setMode(e.target.value)} className="w-40">
            <option value="">All modes</option>
            <option value="interactive">Interactive</option>
            <option value="discovery">Discovery</option>
            <option value="scheduled">Scheduled</option>
          </NativeSelect>
          <NativeSelect value={status} onChange={(e) => setStatus(e.target.value)} className="w-44">
            <option value="">All statuses</option>
            {["completed", "completed_with_errors", "awaiting_approval", "running", "failed", "stopped"].map((s) => (
              <option key={s} value={s}>
                {s.replace(/_/g, " ")}
              </option>
            ))}
          </NativeSelect>
          <NativeSelect value={domain} onChange={(e) => setDomain(e.target.value)} className="w-52">
            <option value="">All domains</option>
            {(domains.data ?? []).map((d) => (
              <option key={d.key} value={d.key}>
                {d.name}
              </option>
            ))}
          </NativeSelect>
        </div>
        <QueryState q={q}>
          {rows.length === 0 ? (
            <EmptyState title="No investigations match" description="Ask a question in Chat or run a scheduled job to create one." />
          ) : (
            <Card className="overflow-hidden">
              <Table>
                <THead>
                  <TR>
                    <TH>Question</TH>
                    <TH>Mode</TH>
                    <TH>Domains</TH>
                    <TH>Capabilities</TH>
                    <TH>Findings</TH>
                    <TH>Queries</TH>
                    <TH>Status</TH>
                    <TH>Started</TH>
                    <TH>Duration</TH>
                  </TR>
                </THead>
                <TBody>
                  {rows.map((i) => (
                    <TR key={i.id} className="cursor-pointer" onClick={() => nav(`/investigations/${i.id}`)}>
                      <TD className="max-w-[360px]">
                        <div className="truncate font-medium text-slate-800">{i.question}</div>
                        <div className="font-mono text-[10.5px] text-muted-foreground">{i.id}</div>
                      </TD>
                      <TD>
                        <Badge variant={i.mode === "discovery" ? "violet" : i.mode === "scheduled" ? "amber" : "blue"}>{i.mode}</Badge>
                      </TD>
                      <TD>
                        <div className="flex flex-wrap gap-1">
                          {(i.domains ?? []).map((d) => (
                            <DomainBadge key={d} domain={d} />
                          ))}
                        </div>
                      </TD>
                      <TD className="max-w-[200px] truncate text-xs text-slate-600">{(i.capabilities ?? []).map((c) => c.id).join(", ") || "—"}</TD>
                      <TD className="tabular-nums">{i.insight_count ?? 0}</TD>
                      <TD className="tabular-nums">{i.query_count}</TD>
                      <TD>
                        <StatusBadge status={i.status} />
                      </TD>
                      <TD className="whitespace-nowrap text-xs">{formatDateTime(i.started_at)}</TD>
                      <TD className="text-xs">{msToHuman(i.duration_ms)}</TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </Card>
          )}
        </QueryState>
      </PageBody>
    </>
  );
}
