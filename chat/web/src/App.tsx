import { lazy, Suspense, useEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ChatShell, OLD_ADMIN_SECTIONS } from "@/layout/ChatShell";
import { Loading } from "@shared/components/common";
import { appHref, configureApps, external } from "@shared/lib/apps";

configureApps({ current: "chat" });

const ChatPage = lazy(() => import("@/pages/Chat/ChatPage"));
const DashboardPage = lazy(() => import("@/pages/Dashboard/DashboardPage"));
const InvestigationsPage = lazy(() => import("@/pages/Investigations/InvestigationsPage"));
const InvestigationDetailPage = lazy(() => import("@/pages/Investigations/InvestigationDetailPage"));
const JobsPage = lazy(() => import("@/pages/ScheduledJobs/JobsPage"));
const JobDetailPage = lazy(() => import("@/pages/ScheduledJobs/JobDetailPage"));
const PlansPage = lazy(() => import("@/pages/Plans/PlansPage"));
const PlanDetailPage = lazy(() => import("@/pages/Plans/PlanDetailPage"));

/** /admin/... and the old admin addresses (/catalog/VM-001, /explorer?entity=x) live in the admin portal. */
export function ToAdmin({ prefix = "" }: { prefix?: string }) {
  const { pathname, search, hash } = useLocation();
  const to = appHref(`${prefix}${pathname}${search}${hash}`);
  useEffect(() => {
    external.go(to);
  }, [to]);
  return <div className="p-6 text-sm text-slate-500">Opening the admin portal…</div>;
}

export default function App() {
  return (
    <Suspense fallback={<div className="p-6"><Loading rows={4} /></div>}>
      <Routes>
        <Route element={<ChatShell />}>
          <Route index element={<Navigate to="/chat" replace />} />
          {/* one route with an optional param so the page stays mounted while a new conversation streams */}
          <Route path="/chat/:conversationId?" element={<ChatPage />} />
          <Route path="/intelligence" element={<DashboardPage />} />
          <Route path="/investigations" element={<InvestigationsPage />} />
          <Route path="/investigations/:id" element={<InvestigationDetailPage />} />
          <Route path="/plans" element={<PlansPage />} />
          <Route path="/plans/:id" element={<PlanDetailPage />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id" element={<JobDetailPage />} />
          <Route path="*" element={<Navigate to="/chat" replace />} />
        </Route>
        <Route path="/admin/*" element={<ToAdmin />} />
        {OLD_ADMIN_SECTIONS.map((p) => (
          <Route key={p} path={`/${p}/*`} element={<ToAdmin prefix="/admin" />} />
        ))}
      </Routes>
    </Suspense>
  );
}
