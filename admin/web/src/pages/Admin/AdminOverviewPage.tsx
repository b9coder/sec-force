import { Link } from "react-router-dom";
import { ArrowRight, SlidersHorizontal } from "lucide-react";
import { useCapabilities, useEntities, usePlaybooks, useRelationships, useSettings, useTables } from "@shared/hooks/queries";
import { useStudioOverview } from "@shared/hooks/studio";
import { Badge, Card, CardContent, CardHeader, CardTitle } from "@shared/components/ui";
import { EmptyState, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { IdentityPicker } from "@/pages/Studio/IdentityPicker";
import { timeAgo } from "@shared/lib/utils";
import { ADMIN_GROUPS } from "./areas";

const n = (v?: unknown[]) => (v ? String(v.length) : "…");

/** The Admin portal home: every area once, grouped, plus what is waiting for review. */
export default function AdminOverviewPage() {
  const entities = useEntities();
  const relationships = useRelationships();
  const capabilities = useCapabilities();
  const playbooks = usePlaybooks();
  const tables = useTables();
  const settings = useSettings();
  const ov = useStudioOverview();
  const llm = settings.data?.llm_resolved;
  const counts = Object.fromEntries((ov.data?.kinds ?? []).map((k) => [k.kind, k.counts]));

  const stat = (to: string, kind?: string): string => {
    if (kind) {
      const c = counts[kind] ?? {};
      const open = (c.draft ?? 0) + (c.in_review ?? 0) + (c.approved ?? 0);
      return ov.data ? `${c.published ?? 0} published${open ? ` · ${open} in progress` : ""}` : "…";
    }
    switch (to) {
      case "/admin/ontology":
        return `${n(entities.data)} entities · ${n(relationships.data)} relationships`;
      case "/admin/catalog": {
        const active = capabilities.data?.filter((c) => c.status === "active").length;
        return capabilities.data ? `${capabilities.data.length} capabilities · ${active} active${ov.data?.capabilities.draft ? ` · ${ov.data.capabilities.draft} unpublished` : ""}` : "…";
      }
      case "/admin/playbooks":
        return `${n(playbooks.data)} playbooks${ov.data?.playbooks.draft ? ` · ${ov.data.playbooks.draft} unpublished` : ""}`;
      case "/admin/evaluation":
        return ov.data ? `${counts.eval_case?.published ?? 0} evaluation cases` : "…";
      case "/admin/governance":
        return ov.data ? `${ov.data.review_queue.length} awaiting review · ${ov.data.open_gaps} gaps · ${ov.data.open_observations} observations` : "…";
      case "/admin/prompts":
        return "Featured, library and analytics";
      case "/admin/explorer":
        return tables.data ? `${tables.data.length} tables · ${tables.data.filter((t) => t.registered).length} registered` : "…";
      case "/admin/settings":
        return llm ? `LLM: ${llm.provider}${llm.live ? "" : " (local dev)"}` : "…";
      default:
        return "";
    }
  };

  return (
    <>
      <PageHeader
        icon={<SlidersHorizontal className="size-4" />}
        title="Administration"
        description="Manage the knowledge, analytics and configuration the agent uses. Changes here affect every analyst and scheduled job."
        actions={<IdentityPicker />}
      />
      <PageBody className="space-y-6">
        {ADMIN_GROUPS.map((g) => (
          <section key={g.title} aria-label={g.title}>
            <div className="mb-2">
              <h2 className="text-[13px] font-semibold uppercase tracking-wide text-slate-500">{g.title}</h2>
              <p className="text-[12px] text-slate-500">{g.description}</p>
            </div>
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
              {g.areas.map((a) => (
                <Link key={a.to} to={a.to} className="group">
                  <Card className="flex h-full flex-col gap-2 p-4 transition-colors group-hover:border-violet-300">
                    <div className="flex items-center gap-2.5">
                      <div className="grid size-8 place-items-center rounded-md bg-violet-50 text-violet-700">
                        <a.icon className="size-4" />
                      </div>
                      <div className="flex-1 font-semibold text-slate-800">{a.label}</div>
                      <ArrowRight className="size-4 text-slate-300 transition-colors group-hover:text-violet-600" />
                    </div>
                    <p className="text-[12.5px] leading-snug text-slate-600">{a.description}</p>
                    <div className="mt-auto pt-1 text-[12px] font-medium tabular-nums text-slate-500">{stat(a.to, a.kind)}</div>
                  </Card>
                </Link>
              ))}
            </div>
          </section>
        ))}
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
              {!ov.data?.recent_activity?.length && <p className="text-xs text-muted-foreground">No changes yet.</p>}
            </CardContent>
          </Card>
        </div>
      </PageBody>
    </>
  );
}
