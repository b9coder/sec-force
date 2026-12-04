import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { ADMIN_SECTIONS, AdminShell, AppShell, ToAdmin } from "@/components/layout/AppShell";
import { Loading } from "@/components/common";
const ChatPage = lazy(() => import("@/pages/Chat/ChatPage"));
const DashboardPage = lazy(() => import("@/pages/Dashboard/DashboardPage"));
const InvestigationsPage = lazy(() => import("@/pages/Investigations/InvestigationsPage"));
const InvestigationDetailPage = lazy(() => import("@/pages/Investigations/InvestigationDetailPage"));
const OntologyPage = lazy(() => import("@/pages/Ontology/OntologyPage"));
const CatalogPage = lazy(() => import("@/pages/IntelligenceCatalog/CatalogPage"));
const CapabilityDetailPage = lazy(() => import("@/pages/IntelligenceCatalog/CapabilityDetailPage"));
const PlaybooksPage = lazy(() => import("@/pages/Playbooks/PlaybooksPage"));
const PlaybookEditorPage = lazy(() => import("@/pages/Playbooks/PlaybookEditorPage"));
const JobsPage = lazy(() => import("@/pages/ScheduledJobs/JobsPage"));
const JobDetailPage = lazy(() => import("@/pages/ScheduledJobs/JobDetailPage"));
const DataExplorerPage = lazy(() => import("@/pages/DataExplorer/DataExplorerPage"));
const SettingsPage = lazy(() => import("@/pages/Settings/SettingsPage"));
const AdminOverviewPage = lazy(() => import("@/pages/Admin/AdminOverviewPage"));
const StudioOverviewPage = lazy(() => import("@/pages/Studio/StudioOverviewPage"));
const RegistryListPage = lazy(() => import("@/pages/Studio/RegistryListPage"));
const RegistryItemPage = lazy(() => import("@/pages/Studio/RegistryItemPage"));
const GovernancePage = lazy(() => import("@/pages/Studio/GovernancePage"));
const EvaluationPage = lazy(() => import("@/pages/Studio/EvaluationPage"));
const PlansPage = lazy(() => import("@/pages/Plans/PlansPage"));
const PlanDetailPage = lazy(() => import("@/pages/Plans/PlanDetailPage"));
const PromptsAdminPage = lazy(() => import("@/pages/Prompts/PromptsAdminPage"));
const PromptEditorPage = lazy(() => import("@/pages/Prompts/PromptEditorPage"));
const PromptAnalyticsPage = lazy(() => import("@/pages/Prompts/PromptAnalyticsPage"));

export default function App() {
  return (
    <Suspense fallback={<div className="p-6"><Loading rows={4} /></div>}>
      <Routes>
      <Route element={<AppShell />}>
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
        {/* old addresses of the admin pages */}
        {ADMIN_SECTIONS.map((p) => (
          <Route key={p} path={`/${p}/*`} element={<ToAdmin />} />
        ))}
        <Route path="*" element={<Navigate to="/chat" replace />} />
      </Route>
      {/* separate portal for managing the ontology, catalog, playbooks, data and settings */}
      <Route path="/admin" element={<AdminShell />}>
        <Route index element={<AdminOverviewPage />} />
        <Route path="ontology" element={<OntologyPage />} />
        <Route path="catalog" element={<CatalogPage />} />
        <Route path="catalog/:id" element={<CapabilityDetailPage />} />
        <Route path="playbooks" element={<PlaybooksPage />} />
        <Route path="playbooks/:key" element={<PlaybookEditorPage />} />
        <Route path="explorer" element={<DataExplorerPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="studio" element={<StudioOverviewPage />} />
        <Route path="studio/:kind" element={<RegistryListPage />} />
        <Route path="studio/:kind/:key" element={<RegistryItemPage />} />
        <Route path="governance" element={<GovernancePage />} />
        <Route path="prompts" element={<PromptsAdminPage />} />
        <Route path="prompts/analytics" element={<PromptAnalyticsPage />} />
        <Route path="prompts/:id" element={<PromptEditorPage />} />
        <Route path="evaluation" element={<EvaluationPage />} />
        <Route path="*" element={<Navigate to="/admin" replace />} />
      </Route>
    </Routes>
    </Suspense>
  );
}
