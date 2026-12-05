import * as React from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ShieldHalf, SlidersHorizontal, type LucideIcon } from "lucide-react";
import { api } from "@shared/services/api";
import { AppLink } from "@shared/lib/apps";
import { cn } from "@shared/lib/utils";

export type NavItem = { to: string; label: string; icon: LucideIcon; end?: boolean; section?: string };

/** The sidebar layout both SecForce web apps use; `switchTo` links to the other app. */
export function Shell({ nav, title, subtitle, admin, switchTo }: { nav: NavItem[]; title: string; subtitle: string; admin?: boolean; switchTo: { to: string; label: string; icon: LucideIcon } }) {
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
        <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 py-2">
          {nav.map((n) => (
            <React.Fragment key={n.to}>
            {n.section && <div className="px-3 pb-1 pt-3 text-[10.5px] font-semibold uppercase tracking-wider text-slate-500">{n.section}</div>}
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
            </React.Fragment>
          ))}
        </nav>
        <div className="px-2 pb-2">
          <AppLink
            to={switchTo.to}
            className="flex items-center gap-2.5 rounded-md border border-sidebar-border px-3 py-2 text-[13px] text-slate-300 transition-colors hover:bg-sidebar-2/70 hover:text-white"
          >
            <switchTo.icon className="size-4" />
            {switchTo.label}
          </AppLink>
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
