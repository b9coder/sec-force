import * as React from "react";
import { useNavigate } from "react-router-dom";
import { BookOpen, CheckCircle2, CircleAlert, Plus } from "lucide-react";
import { useCapabilities, useDomains } from "@shared/hooks/queries";
import { Button, Card, Input, NativeSelect, Table, TBody, TD, TH, THead, TR, Tip } from "@shared/components/ui";
import { DomainBadge, EmptyState, PageBody, PageHeader, QueryState, StatusBadge } from "@shared/components/common";
import { timeAgo } from "@shared/lib/utils";
import { CapabilityForm } from "./CapabilityForm";

export default function CatalogPage() {
  const caps = useCapabilities();
  const domains = useDomains();
  const nav = useNavigate();
  const [domain, setDomain] = React.useState("");
  const [status, setStatus] = React.useState("");
  const [text, setText] = React.useState("");
  const [creating, setCreating] = React.useState(false);
  const rows = (caps.data ?? []).filter(
    (c) => (!domain || c.domain === domain) && (!status || c.status === status) && (!text || `${c.id} ${c.name} ${c.description} ${c.keywords.join(" ")}`.toLowerCase().includes(text.toLowerCase())),
  );
  const counts = (caps.data ?? []).reduce<Record<string, number>>((a, c) => ((a[c.domain] = (a[c.domain] ?? 0) + 1), a), {});

  return (
    <>
      <PageHeader
        icon={<BookOpen className="size-4" />}
        title="Analytical Catalog"
        description="Governed analytical capabilities the agent can select and run. Each one declares the ontology it needs, its methodology, detection criteria and playbook."
        actions={<Button onClick={() => setCreating(true)}><Plus /> New capability</Button>}
      />
      <PageBody>
        <div className="flex flex-wrap items-center gap-2">
          <Input placeholder="Search capabilities…" value={text} onChange={(e) => setText(e.target.value)} className="w-72" />
          <NativeSelect value={domain} onChange={(e) => setDomain(e.target.value)} className="w-56">
            <option value="">All domains ({caps.data?.length ?? 0})</option>
            {(domains.data ?? []).map((d) => <option key={d.key} value={d.key}>{d.name} ({counts[d.key] ?? 0})</option>)}
          </NativeSelect>
          <NativeSelect value={status} onChange={(e) => setStatus(e.target.value)} className="w-40">
            <option value="">Any status</option><option value="active">Active</option><option value="draft">Draft</option><option value="inactive">Inactive</option>
          </NativeSelect>
        </div>
        <QueryState q={caps}>
          {rows.length === 0 ? (
            <EmptyState title="No capabilities match" />
          ) : (
            <Card className="overflow-hidden">
              <Table>
                <THead><TR><TH>ID</TH><TH>Capability</TH><TH>Domain</TH><TH>Playbook</TH><TH>Ready</TH><TH>Last test</TH><TH>Version</TH><TH>Status</TH></TR></THead>
                <TBody>
                  {rows.map((c) => (
                    <TR key={c.id} className="cursor-pointer" onClick={() => nav(`/admin/catalog/${c.id}`)}>
                      <TD className="whitespace-nowrap font-mono text-xs text-slate-600">{c.id}</TD>
                      <TD className="max-w-[420px]">
                        <div className="font-medium text-slate-800">{c.name}</div>
                        <div className="truncate text-xs text-muted-foreground">{c.description}</div>
                      </TD>
                      <TD><DomainBadge domain={c.domain} /></TD>
                      <TD className="text-xs text-slate-600">{c.playbook_key ?? "—"}</TD>
                      <TD>
                        {c.readiness?.length ? (
                          <Tip content={c.readiness.join("; ")}><CircleAlert className="size-4 text-amber-600" /></Tip>
                        ) : (
                          <CheckCircle2 className="size-4 text-green-600" />
                        )}
                      </TD>
                      <TD className="text-xs">
                        {c.last_test_status ? (
                          <Tip content={c.last_test_summary ?? ""}>
                            <span className="inline-flex items-center gap-1.5"><StatusBadge status={c.last_test_status} />{timeAgo(c.last_test_at)}</span>
                          </Tip>
                        ) : "—"}
                      </TD>
                      <TD className="tabular-nums text-xs">v{c.version}</TD>
                      <TD><StatusBadge status={c.status} /></TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </Card>
          )}
        </QueryState>
      </PageBody>
      <CapabilityForm open={creating} onOpenChange={setCreating} onSaved={(c) => nav(`/admin/catalog/${c.id}`)} />
    </>
  );
}
