import { Link } from "react-router-dom";
import { ArrowRight, MessageSquareText, BookOpen, BrainCircuit, Database, Network, Settings, SlidersHorizontal, Workflow, type LucideIcon } from "lucide-react";
import { useCapabilities, useEntities, usePlaybooks, useRelationships, useSettings, useTables } from "@/hooks/queries";
import { Card } from "@/components/ui";
import { PageBody, PageHeader } from "@/components/common";

type Area = { to: string; label: string; icon: LucideIcon; description: string; stat?: string };

const n = (v?: unknown[]) => (v ? String(v.length) : "…");

export default function AdminOverviewPage() {
  const entities = useEntities();
  const relationships = useRelationships();
  const capabilities = useCapabilities();
  const playbooks = usePlaybooks();
  const tables = useTables();
  const settings = useSettings();
  const llm = settings.data?.llm_resolved;
  const active = capabilities.data?.filter((c) => c.status === "active").length;
  const registered = tables.data?.filter((t) => t.registered).length;

  const areas: Area[] = [
    { to: "/admin/studio", label: "Agent Intelligence Studio", icon: BrainCircuit, description: "Business glossary, metrics, approved queries, policies, output schemas, evaluation and governance: what the agent may know and do.",
      stat: "Governed, versioned definitions" },
    { to: "/admin/prompts", label: "Prompt Management", icon: MessageSquareText, description: "The prompt library analysts start conversations from: featured prompts, the searchable catalogue, publication and usage analytics.",
      stat: "Featured, library and analytics" },
    { to: "/admin/ontology", label: "Ontology", icon: Network, description: "Entities, relationships and the tables behind them: how the agent understands your security data.",
      stat: `${n(entities.data)} entities · ${n(relationships.data)} relationships` },
    { to: "/admin/catalog", label: "Analytical Catalog", icon: BookOpen, description: "The governed analytical capabilities the agent can run, with their detection criteria and scoring.",
      stat: capabilities.data ? `${capabilities.data.length} capabilities · ${active} active` : "…" },
    { to: "/admin/playbooks", label: "Playbooks", icon: Workflow, description: "Reusable, typed analysis procedures that capabilities run with their own parameters.",
      stat: `${n(playbooks.data)} playbooks` },
    { to: "/admin/explorer", label: "Data Explorer", icon: Database, description: "Browse entity records, follow relationships and preview governed SQL.",
      stat: tables.data ? `${tables.data.length} tables · ${registered} registered` : "…" },
    { to: "/admin/settings", label: "Settings", icon: Settings, description: "Language model provider, email delivery and other configuration.",
      stat: llm ? `LLM: ${llm.provider}${llm.live ? "" : " (local dev)"}` : "…" },
  ];

  return (
    <>
      <PageHeader
        icon={<SlidersHorizontal className="size-4" />}
        title="Administration"
        description="Manage the knowledge, analytics and configuration the agent uses. Changes here affect every analyst and scheduled job."
      />
      <PageBody>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {areas.map((a) => (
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
                <div className="mt-auto pt-1 text-[12px] font-medium tabular-nums text-slate-500">{a.stat}</div>
              </Card>
            </Link>
          ))}
        </div>
      </PageBody>
    </>
  );
}
