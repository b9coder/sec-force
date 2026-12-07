import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";
import { AdminShell } from "@/layout/AdminShell";
import { Loading } from "@shared/components/common";
import { FieldHelpProvider, type FieldHelpMap } from "@shared/components/ui";
import { HELP } from "@/help/fieldHelp";
import { configureApps } from "@shared/lib/apps";

configureApps({ current: "admin" });

const OntologyPage = lazy(() => import("@/pages/Ontology/OntologyPage"));
const CatalogPage = lazy(() => import("@/pages/IntelligenceCatalog/CatalogPage"));
const CapabilityDetailPage = lazy(() => import("@/pages/IntelligenceCatalog/CapabilityDetailPage"));
const PlaybooksPage = lazy(() => import("@/pages/Playbooks/PlaybooksPage"));
const PlaybookEditorPage = lazy(() => import("@/pages/Playbooks/PlaybookEditorPage"));
const DataExplorerPage = lazy(() => import("@/pages/DataExplorer/DataExplorerPage"));
const SettingsPage = lazy(() => import("@/pages/Settings/SettingsPage"));
const ExternalSourcesPage = lazy(() => import("@/pages/ExternalSources/ExternalSourcesPage"));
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

/** Every admin form explains its fields: the route's help map gives each field an info icon. */
const help = (map: FieldHelpMap, el: ReactNode) => <FieldHelpProvider help={map}>{el}</FieldHelpProvider>;

export default function App() {
  return (
    <Suspense fallback={<div className="p-6"><Loading rows={4} /></div>}>
      <Routes>
        {/* the admin portal: managing the ontology, catalog, playbooks, Studio registries, prompts, data and settings */}
        <Route path="/admin" element={<AdminShell />}>
          <Route index element={<AdminOverviewPage />} />
          <Route path="knowledge-manager" element={help(HELP.knowledgeManager, <KnowledgeManagerPage />)} />
          <Route path="ontology" element={<OntologyPage />} />
          <Route path="catalog" element={help(HELP.capability, <CatalogPage />)} />
          <Route path="catalog/:id" element={help(HELP.capability, <CapabilityDetailPage />)} />
          <Route path="playbooks" element={help(HELP.playbook, <PlaybooksPage />)} />
          <Route path="playbooks/:key" element={help(HELP.playbook, <PlaybookEditorPage />)} />
          <Route path="explorer" element={<DataExplorerPage />} />
          <Route path="external-sources" element={<ExternalSourcesPage />} />
          <Route path="settings" element={help(HELP.settings, <SettingsPage />)} />
          <Route path="studio" element={<Navigate to="/admin" replace />} /> {/* the former Studio hub: its areas are on the Admin overview */}
          <Route path="security-context" element={help(HELP.securityContext, <SecurityContextListPage />)} />
          <Route path="security-context/:key" element={help(HELP.securityContext, <SecurityContextItemPage />)} />
          <Route path="studio/security_context" element={<Navigate to="/admin/security-context" replace />} />
          <Route path="studio/security_context/:key" element={<ContextRedirect />} />
          <Route path="studio/:kind" element={help(HELP.registry, <RegistryListPage />)} />
          <Route path="studio/:kind/:key" element={help(HELP.registry, <RegistryItemPage />)} />
          <Route path="governance" element={<GovernancePage />} />
          <Route path="prompts" element={help(HELP.prompt, <PromptsAdminPage />)} />
          <Route path="prompts/analytics" element={help(HELP.prompt, <PromptAnalyticsPage />)} />
          <Route path="prompts/:id" element={help(HELP.prompt, <PromptEditorPage />)} />
          <Route path="evaluation" element={<EvaluationPage />} />
          <Route path="*" element={<Navigate to="/admin" replace />} />
        </Route>
        <Route path="*" element={<Navigate to="/admin" replace />} />
      </Routes>
    </Suspense>
  );
}
