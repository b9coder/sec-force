import * as React from "react";
import { Link, NavLink, Navigate, Outlet, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, MessageSquareText, BookOpen, BrainCircuit, ClipboardCheck, GitBranch, ListChecks, Bot, CalendarClock, Database, LayoutDashboard, LayoutGrid, Network, Search, Settings, ShieldHalf, SlidersHorizontal, Workflow, type LucideIcon } from "lucide-react";
import { api } from "@/services/api";
import { cn } from "@/lib/utils";

type NavItem = { to: string; label: string; icon: LucideIcon; end?: boolean };

/* The analyst portal: asking questions and acting on the results. */
const ANALYST_NAV: NavItem[] = [
  { to: "/chat", label: "Chat", icon: Bot },
  { to: "/intelligence", label: "Security Intelligence", icon: LayoutDashboard },
  { to: "/investigations", label: "Investigations", icon: Search },
  { to: "/plans", label: "Analysis Plans", icon: ListChecks },
  { to: "/jobs", label: "Scheduled Jobs", icon: CalendarClock },
];

/* The admin portal: managing what the agent knows and can run. */
export const ADMIN_SECTIONS = ["ontology", "catalog", "playbooks", "explorer", "settings"] as const;
const ADMIN_NAV: NavItem[] = [
  { to: "/admin", label: "Overview", icon: LayoutGrid, end: true },
  { to: "/admin/studio", label: "Agent Intelligence Studio", icon: BrainCircuit },
  { to: "/admin/prompts", label: "Prompt Management", icon: MessageSquareText },
  { to: "/admin/ontology", label: "Ontology", icon: Network },
  { to: "/admin/catalog", label: "Analytical Catalog", icon: BookOpen },
  { to: "/admin/playbooks", label: "Playbooks", icon: Workflow },
  { to: "/admin/explorer", label: "Data Explorer", icon: Database },
  { to: "/admin/evaluation", label: "Evaluation", icon: ClipboardCheck },
  { to: "/admin/governance", label: "Governance", icon: GitBranch },
  { to: "/admin/settings", label: "Settings", icon: Settings },
];

function Shell({ nav, title, subtitle, admin, switchTo }: { nav: NavItem[]; title: string; subtitle: string; admin?: boolean; switchTo: { to: string; label: string; icon: LucideIcon } }) {
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<{ status: string; database: string; dataset_as_of?: string }>("/api/health"), refetchInterval: 30_000 });
  const llm = useQuery({ queryKey: ["settings"], queryFn: () => api.get<any>("/api/settings") });
  const resolved = llm.data?.llm_resolved;
  React.useEffect(() => {
    document.title = admin ? "SecForce · Admin portal" : "SecForce · Security Intelligence";
  }, [admin]);
  const accent = admin ? "shadow-[inset_2px_0_0_#8b5cf6]" : "shadow-[inset_2px_0_0_#3b82f6]";
  return (
    <div className="flex h-full">
      <aside className="flex w-60 shrink-0 flex-col bg-sidebar text-sidebar-foreground">
        <div className="flex items-center gap-2.5 px-4 py-4">
          <div className={cn("grid size-8 place-items-center rounded-md text-white", admin ? "bg-violet-600" : "bg-blue-600")}>
            {admin ? <SlidersHorizontal className="size-5" /> : <ShieldHalf className="size-5" />}
          </div>
          <div className="leading-tight">
            <div className="text-[14px] font-semibold text-white">{title}</div>
            <div className="text-[11px] text-slate-400">{subtitle}</div>
          </div>
        </div>
        {admin && (
          <div className="mx-4 mb-1 rounded-md bg-violet-500/15 px-2.5 py-1.5 text-[11px] leading-snug text-violet-200">
            Changes here affect every analyst and scheduled job.
          </div>
        )}
        <nav className="flex-1 space-y-0.5 px-2 py-2">
          {nav.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.end}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-2.5 rounded-md px-3 py-2 text-[13px] transition-colors",
                  isActive ? cn("bg-sidebar-2 font-medium text-white", accent) : "text-slate-400 hover:bg-sidebar-2/70 hover:text-slate-200",
                )
              }
            >
              <n.icon className="size-4" />
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="px-2 pb-2">
          <Link
            to={switchTo.to}
            className="flex items-center gap-2.5 rounded-md border border-sidebar-border px-3 py-2 text-[13px] text-slate-300 transition-colors hover:bg-sidebar-2/70 hover:text-white"
          >
            <switchTo.icon className="size-4" />
            {switchTo.label}
          </Link>
        </div>
        <div className="space-y-1.5 border-t border-sidebar-border px-4 py-3 text-[11px] text-slate-400">
          <div className="flex items-center gap-2">
            <span className={cn("size-1.5 rounded-full", health.data?.database === "ok" ? "bg-green-500" : "bg-red-500")} />
            Data {health.data?.database === "ok" ? `as of ${health.data?.dataset_as_of ?? "—"}` : "unavailable"}
          </div>
          <div className="flex items-center gap-2">
            <span className={cn("size-1.5 rounded-full", resolved?.live ? "bg-green-500" : "bg-amber-500")} />
            LLM: {resolved ? `${resolved.provider}${resolved.live ? "" : " (local dev)"}` : "—"}
          </div>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-y-auto">
        <Outlet />
      </main>
    </div>
  );
}

export function AppShell() {
  return <Shell nav={ANALYST_NAV} title="SecForce" subtitle="Security Intelligence" switchTo={{ to: "/admin", label: "Admin portal", icon: SlidersHorizontal }} />;
}

export function AdminShell() {
  return <Shell nav={ADMIN_NAV} title="SecForce Admin" subtitle="Knowledge, analytics and configuration" admin switchTo={{ to: "/chat", label: "Back to analyst workspace", icon: ArrowLeft }} />;
}

/* Old addresses (/catalog/VM-001, /explorer?entity=x) move under /admin, keeping the rest of the path and the query. */
export function ToAdmin() {
  const { pathname, search, hash } = useLocation();
  return <Navigate to={`/admin${pathname}${search}${hash}`} replace />;
}
