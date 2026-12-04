import * as React from "react";
import { Link } from "react-router-dom";
import { ArrowRight, BrainCircuit, UserCog } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { getIdentity, setIdentity } from "@/services/api";
import { useStudioOverview } from "@/hooks/studio";
import { Badge, Card, CardContent, CardHeader, CardTitle, Input, NativeSelect } from "@/components/ui";
import { EmptyState, PageBody, PageHeader, StatusBadge } from "@/components/common";
import { timeAgo } from "@/lib/utils";
import { STUDIO_SECTIONS } from "./kinds";

export function IdentityPicker() {
  const qc = useQueryClient();
  const ov = useStudioOverview();
  const current = getIdentity();
  const [user, setUser] = React.useState(current?.user ?? "");
  const roles = ov.data?.identity.roles ?? ["admin", "sme", "approver", "analyst", "contractor"];
  const apply = (u: string, r: string) => {
    setIdentity(u || r ? { user: u || "local-user", role: r || "admin" } : null);
    qc.invalidateQueries();
  };
  return (
    <div className="flex items-center gap-2 text-xs text-slate-600" title="SecForce has no login yet. Governance actions are attributed to this name and role.">
      <UserCog className="size-4 text-slate-400" />
      <span>Acting as</span>
      <Input className="h-7 w-32 text-xs" placeholder={ov.data?.identity.user ?? "user"} value={user} onChange={(e) => setUser(e.target.value)} onBlur={() => apply(user, current?.role ?? ov.data?.identity.role ?? "admin")} />
      <NativeSelect className="h-7 w-28 text-xs" value={current?.role ?? ov.data?.identity.role ?? "admin"} onChange={(e) => apply(user || current?.user || "", e.target.value)}>
        {roles.map((r) => <option key={r} value={r}>{r}</option>)}
      </NativeSelect>
    </div>
  );
}

export default function StudioOverviewPage() {
  const ov = useStudioOverview();
  const counts = Object.fromEntries((ov.data?.kinds ?? []).map((k) => [k.kind, k.counts]));
  const stat = (kind?: string, to?: string) => {
    if (kind) {
      const c = counts[kind] ?? {};
      const pub = c.published ?? 0;
      const open = (c.draft ?? 0) + (c.in_review ?? 0) + (c.approved ?? 0);
      return `${pub} published${open ? ` · ${open} in progress` : ""}`;
    }
    if (!ov.data) return "…";
    if (to === "/admin/ontology") return `${ov.data.ontology.entities} entities · ${ov.data.ontology.relationships} relationships`;
    if (to === "/admin/catalog") return `${ov.data.capabilities.total} capabilities · ${ov.data.capabilities.draft} unpublished`;
    if (to === "/admin/playbooks") return `${ov.data.playbooks.total} playbooks · ${ov.data.playbooks.draft} unpublished`;
    if (to === "/admin/evaluation") return `${counts.eval_case?.published ?? 0} evaluation cases`;
    if (to === "/admin/governance") return `${ov.data.review_queue.length} awaiting review · ${ov.data.open_gaps} gaps · ${ov.data.open_observations} observations`;
    return "";
  };
  return (
    <>
      <PageHeader
        icon={<BrainCircuit className="size-4" />}
        title="Agent Intelligence Studio"
        description="Govern what the agent knows and how it reasons. Agents only use published versions; drafts can be tested without affecting anyone."
        actions={<IdentityPicker />}
      />
      <PageBody className="space-y-5">
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {STUDIO_SECTIONS.map((s) => (
            <Link key={s.to} to={s.to} className="group">
              <Card className="flex h-full flex-col gap-2 p-4 transition-colors group-hover:border-violet-300">
                <div className="flex items-center gap-2.5">
                  <div className="grid size-8 place-items-center rounded-md bg-violet-50 text-violet-700"><s.icon className="size-4" /></div>
                  <div className="flex-1 font-semibold text-slate-800">{s.label}</div>
                  <ArrowRight className="size-4 text-slate-300 transition-colors group-hover:text-violet-600" />
                </div>
                <p className="text-[12.5px] leading-snug text-slate-600">{s.description}</p>
                <div className="mt-auto pt-1 text-[12px] font-medium tabular-nums text-slate-500">{stat(s.kind, s.to)}</div>
              </Card>
            </Link>
          ))}
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader><CardTitle>Waiting for review</CardTitle><Link to="/admin/governance" className="text-xs text-blue-700 hover:underline">Governance</Link></CardHeader>
            <CardContent className="space-y-1.5">
              {(ov.data?.review_queue ?? []).slice(0, 8).map((a) => (
                <Link key={a.id} to={`/admin/studio/${a.kind}/${encodeURIComponent(a.key)}`} className="flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs hover:bg-slate-50">
                  <Badge variant="secondary">{a.kind.replace(/_/g, " ")}</Badge>
                  <span className="min-w-0 flex-1 truncate font-medium text-slate-800">{a.name}</span>
                  <span className="text-slate-400">v{a.version}</span>
                  <StatusBadge status={a.status} />
                </Link>
              ))}
              {!ov.data?.review_queue.length && <EmptyState title="Nothing waiting for review" />}
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle>Recent activity</CardTitle></CardHeader>
            <CardContent className="space-y-1">
              {(ov.data?.recent_activity ?? []).map((e) => (
                <div key={e.id} className="flex items-center gap-2 text-xs text-slate-600">
                  <span className="w-16 shrink-0 text-slate-400">{timeAgo(e.at)}</span>
                  <Badge variant="outline">{e.action}</Badge>
                  <span className="min-w-0 flex-1 truncate">{e.kind.replace(/_/g, " ")} <span className="font-mono">{e.key}</span>{e.version ? ` v${e.version}` : ""}</span>
                  <span className="text-slate-400">{e.actor} ({e.role})</span>
                </div>
              ))}
            </CardContent>
          </Card>
        </div>
      </PageBody>
    </>
  );
}
