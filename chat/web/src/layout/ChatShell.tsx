import { Bot, CalendarClock, LayoutDashboard, ListChecks, Search, SlidersHorizontal } from "lucide-react";
import { Shell, type NavItem } from "@shared/components/layout/Shell";

/* The analyst portal: asking questions and acting on the results. */
const ANALYST_NAV: NavItem[] = [
  { to: "/chat", label: "Chat", icon: Bot },
  { to: "/intelligence", label: "Security Intelligence", icon: LayoutDashboard },
  { to: "/investigations", label: "Investigations", icon: Search },
  { to: "/plans", label: "Analysis Plans", icon: ListChecks },
  { to: "/jobs", label: "Scheduled Jobs", icon: CalendarClock },
];

/* Admin pages that used to live at the top level of the analyst app: their old addresses open the admin portal. */
export const OLD_ADMIN_SECTIONS = ["ontology", "catalog", "playbooks", "explorer", "settings"] as const;

export function ChatShell() {
  return <Shell nav={ANALYST_NAV} title="SecForce" subtitle="Security Intelligence" switchTo={{ to: "/admin", label: "Admin portal", icon: SlidersHorizontal }} />;
}
