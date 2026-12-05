import { ArrowLeft, LayoutGrid } from "lucide-react";
import { Shell, type NavItem } from "@shared/components/layout/Shell";
import { ADMIN_GROUPS } from "@/pages/Admin/areas";

/* The admin portal: managing what the agent knows and can run. */
const ADMIN_NAV: NavItem[] = [
  { to: "/admin", label: "Overview", icon: LayoutGrid, end: true },
  ...ADMIN_GROUPS.flatMap((g) => g.areas.map((a, i) => ({ to: a.to, label: a.label, icon: a.icon, section: i === 0 ? g.title : undefined }))),
];

export function AdminShell() {
  return <Shell nav={ADMIN_NAV} title="SecForce Admin" subtitle="Knowledge, analytics and configuration" admin switchTo={{ to: "/chat", label: "Back to analyst workspace", icon: ArrowLeft }} />;
}
