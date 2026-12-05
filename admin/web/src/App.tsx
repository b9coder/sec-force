import { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";
import { AdminShell } from "@/layout/AdminShell";
import { Loading } from "@shared/components/common";
import { configureApps } from "@shared/lib/apps";

configureApps({ current: "admin" });

const OntologyPage = lazy(() => import("@/pages/Ontology/OntologyPage"));
const CatalogPage = lazy(() => import("@/pages/IntelligenceCatalog/CatalogPage"));
const CapabilityDetailPage = lazy(() => import("@/pages/IntelligenceCatalog/CapabilityDetailPage"));
const PlaybooksPage = lazy(() => import("@/pages/Playbooks/PlaybooksPage"));
const PlaybookEditorPage = lazy(() => import("@/pages/Playbooks/PlaybookEditorPage"));
const DataExplorerPage = lazy(() => import("@/pages/DataExplorer/DataExplorerPage"));
const SettingsPage = lazy(() => import("@/pages/Settings/SettingsPage"));
const AdminOverviewPage = lazy(() => import("@/pages/Admin/AdminOverviewPage"));
const RegistryListPage = lazy(() => import("@/pages/Studio/RegistryListPage"));
const RegistryItemPage = lazy(() => import("@/pages/Studio/RegistryItemPage"));
const GovernancePage = lazy(() => import("@/pages/Studio/GovernancePage"));
const EvaluationPage = lazy(() => import("@/pages/Studio/EvaluationPage"));
const SecurityContextListPage = lazy(() => import("@/pages/SecurityContext/SecurityContextListPage"));
const SecurityContextItemPage = lazy(() => import("@/pages/SecurityContext/SecurityContextItemPage"));
const KnowledgeManagerPage = lazy(() => import("@/pages/KnowledgeManager/KnowledgeManagerPage"));
const PromptsAdminPage = lazy(() => import("@/pages/Prompts/PromptsAdminPage"));
const PromptEditorPage = lazy(() => import("@/pages/Prompts/PromptEditorPage"));
const PromptAnalyticsPage = lazy(() => import("@/pages/Prompts/PromptAnalyticsPage"));

/** Security context items have their own module; generic registry links (review queue, audit) land there. */
function ContextRedirect() {
  const { key = "" } = useParams();
  return <Navigate to={`/admin/security-context/${encodeURIComponent(key)}`} replace />;
}

export default function App() {
  return (
    <Suspense fallback={<div className="p-6"><Loading rows={4} /></div>}>
      <Routes>
        {/* the admin portal: managing the ontology, catalog, playbooks, Studio registries, prompts, data and settings */}
        <Route path="/admin" element={<AdminShell />}>
          <Route index element={<AdminOverviewPage />} />
          <Route path="knowledge-manager" element={<KnowledgeManagerPage />} />
          <Route path="ontology" element={<OntologyPage />} />
          <Route path="catalog" element={<CatalogPage />} />
          <Route path="catalog/:id" element={<CapabilityDetailPage />} />
          <Route path="playbooks" element={<PlaybooksPage />} />
          <Route path="playbooks/:key" element={<PlaybookEditorPage />} />
          <Route path="explorer" element={<DataExplorerPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="studio" element={<Navigate to="/admin" replace />} /> {/* the former Studio hub: its areas are on the Admin overview */}
          <Route path="security-context" element={<SecurityContextListPage />} />
          <Route path="security-context/:key" element={<SecurityContextItemPage />} />
          <Route path="studio/security_context" element={<Navigate to="/admin/security-context" replace />} />
          <Route path="studio/security_context/:key" element={<ContextRedirect />} />
          <Route path="studio/:kind" element={<RegistryListPage />} />
          <Route path="studio/:kind/:key" element={<RegistryItemPage />} />
          <Route path="governance" element={<GovernancePage />} />
          <Route path="prompts" element={<PromptsAdminPage />} />
          <Route path="prompts/analytics" element={<PromptAnalyticsPage />} />
          <Route path="prompts/:id" element={<PromptEditorPage />} />
          <Route path="evaluation" element={<EvaluationPage />} />
          <Route path="*" element={<Navigate to="/admin" replace />} />
        </Route>
        <Route path="*" element={<Navigate to="/admin" replace />} />
      </Routes>
    </Suspense>
  );
}
