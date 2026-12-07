import * as React from "react";
import { useNavigate } from "react-router-dom";
import { BookOpen, CheckCircle2, CircleAlert, Plus } from "lucide-react";
import { useCapabilities, useDomains } from "@shared/hooks/queries";
import { Button, Card, Input, NativeSelect, Table, TBody, TD, TH, THead, TR, Tip } from "@shared/components/ui";
import { DomainBadge, EmptyState, PageBody, PageHeader, QueryState, StatusBadge } from "@shared/components/common";
import { cn, timeAgo } from "@shared/lib/utils";
import { ANALYTICS_TYPES, type AnalyticsType } from "@shared/types";
import { AnalyticsTypeBadge, PERSPECTIVES } from "@shared/components/insights/Perspective";
import { CapabilityForm } from "./CapabilityForm";

export default function CatalogPage() {
  const caps = useCapabilities();
  const domains = useDomains();
  const nav = useNavigate();
  const [domain, setDomain] = React.useState("");
  const [status, setStatus] = React.useState("");
  const [text, setText] = React.useState("");
  const [kinds, setKinds] = React.useState<AnalyticsType[]>([]);
  const perspectivesOf = (c: { analytics_type?: AnalyticsType; analytics_perspectives?: AnalyticsType[] }) =>
    c.analytics_perspectives?.length ? c.analytics_perspectives : [c.analytics_type ?? "descriptive"];
  const [creating, setCreating] = React.useState(false);
  const rows = (caps.data ?? []).filter(
    (c) => (!domain || c.domain === domain) && (!status || c.status === status) && (!kinds.length || perspectivesOf(c).some((k) => kinds.includes(k))) && (!text || `${c.id} ${c.name} ${c.description} ${c.keywords.join(" ")}`.toLowerCase().includes(text.toLowerCase())),
  );
  const counts = (caps.data ?? []).reduce<Record<string, number>>((a, c) => ((a[c.domain] = (a[c.domain] ?? 0) + 1), a), {});
  // a capability counts under every perspective it supports (its primary one first)
  const inDomain = (caps.data ?? []).filter((c) => !domain || c.domain === domain);
  const typeCounts = Object.fromEntries(ANALYTICS_TYPES.map((t) => [t, inDomain.filter((c) => perspectivesOf(c).includes(t)).length]));
  const toggle = (t: AnalyticsType) => setKinds((k) => (k.includes(t) ? k.filter((x) => x !== t) : [...k, t]));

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
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Analytical perspective">
          <span className="mr-1 text-xs text-muted-foreground">Perspective:</span>
          {ANALYTICS_TYPES.map((t) => {
            const P = PERSPECTIVES[t];
            const on = kinds.includes(t);
            return (
              <Tip key={t} content={`${P.question} Includes capabilities that support it as a secondary perspective.`}>
                <button
                  type="button"
                  aria-pressed={on}
                  onClick={() => toggle(t)}
                  className={cn("inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                    on ? "border-slate-900 bg-slate-900 text-white" : "bg-white text-slate-700 hover:bg-slate-50")}
                >
                  <P.icon className="size-3.5" /> {P.label} <span className={cn("tabular-nums", on ? "text-slate-300" : "text-muted-foreground")}>{typeCounts[t]}</span>
                </button>
              </Tip>
            );
          })}
          {kinds.length > 0 && <Button size="sm" variant="ghost" onClick={() => setKinds([])}>Clear</Button>}
        </div>
        <QueryState q={caps}>
          {rows.length === 0 ? (
            <EmptyState title="No capabilities match" />
          ) : (
            <Card className="overflow-hidden">
              <Table>
                <THead><TR><TH>ID</TH><TH>Capability</TH><TH>Type</TH><TH>Domain</TH><TH>Playbook</TH><TH>Ready</TH><TH>Last test</TH><TH>Version</TH><TH>Status</TH></TR></THead>
                <TBody>
                  {rows.map((c) => (
                    <TR key={c.id} className="cursor-pointer" onClick={() => nav(`/admin/catalog/${c.id}`)}>
                      <TD className="whitespace-nowrap font-mono text-xs text-slate-600">{c.id}</TD>
                      <TD className="max-w-[420px]">
                        <div className="font-medium text-slate-800">{c.name}</div>
                        <div className="truncate text-xs text-muted-foreground">{c.description}</div>
                      </TD>
                      <TD>
                        <div className="flex flex-wrap gap-1">
                          <AnalyticsTypeBadge type={c.analytics_type} />
                          {perspectivesOf(c).filter((t) => t !== (c.analytics_type ?? "descriptive")).map((t) => <AnalyticsTypeBadge key={t} type={t} secondary />)}
                        </div>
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
