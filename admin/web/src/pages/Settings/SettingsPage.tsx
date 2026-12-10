import * as React from "react";
import { HELP } from "@/help/fieldHelp";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, KeyRound, Save, Settings, XCircle } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation, useSettings } from "@shared/hooks/queries";
import { Badge, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, NativeSelect, Switch, InfoTip } from "@shared/components/ui";
import { ErrorState, KeyValue, Loading, PageBody, PageHeader } from "@shared/components/common";

const SECTIONS: { key: string; title: string; description: string }[] = [
  { key: "llm", title: "Language model", description: "Provider selection for reasoning, SQL generation and hypotheses. API keys are read from environment variables only and are never shown here." },
  { key: "knowledge", title: "Knowledge the agent uses", description: "Switch off a whole kind of managed knowledge: the agent then ignores every item of that kind, and the items stay in the Studio, versioned and editable. Agent policies, output schemas and the ontology are guardrails and structure, so they are always on. Individual items are switched off on their own pages." },
  { key: "agent", title: "Agent behaviour", description: "Human-in-the-loop and cross-domain discovery." },
  { key: "limits", title: "Query governance", description: "Budgets and limits applied to every investigation." },
  { key: "email", title: "Email delivery", description: "Dev mode stores messages in the outbox and as .eml files. SMTP mode sends using SMTP_PASSWORD from the environment." },
  { key: "scheduler", title: "Scheduler", description: "Background execution of scheduled jobs." },
  { key: "preferences", title: "Preferences", description: "Display preferences for this workspace." },
];

const CHOICES: Record<string, string[]> = {
  "email.mode": ["dev", "smtp"],
  "preferences.default_domain": ["all", "vulnerability", "soc", "third_party"],
  "preferences.theme": ["light"],
};

const LABELS: Record<string, string> = {
  use_analytical_catalog: "Analytical catalog and playbooks (off: questions are answered with data queries only)",
  use_business_glossary: "Business glossary",
  use_metric_registry: "Metric registry (capabilities whose playbooks compute registered metrics are switched off too)",
  use_approved_queries: "Approved queries (capabilities whose playbooks run approved queries are switched off too)",
  use_security_context: "Security context definitions",
  use_actions_catalog: "Actions catalog (proposed actions)",
  require_plan_approval: "Require analyst approval of the plan before running (interactive chat)",
  cross_domain_discovery: "Explore related domains and propose cross-domain hypotheses",
  max_relationship_hops: "Max relationship hops",
  enable_hypotheses: "Generate hypotheses with the LLM",
  enable_sql_generation: "Allow LLM-generated SQL for ad-hoc questions (always validated)",
  max_capabilities_per_run: "Max capabilities per chat question",
  max_complementary_per_run: "Max complementary analyses per question",
  discovery_max_capabilities: "Max capabilities in discovery mode",
  discovery_top_n: "Signals returned by discovery",
  max_queries_per_run: "Query budget per investigation",
  max_rows_per_query: "Row limit per query",
  statement_timeout_ms: "Statement timeout (ms)",
  min_confidence: "Minimum confidence to report (0–1)",
  app_base_url: "App base URL (links in emails)",
  misfire_grace_seconds: "Misfire grace (seconds)",
};

function humanize(k: string) {
  return LABELS[k] ?? k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

function SectionForm({ section, values, llmOptions, title, description }: { section: string; values: Record<string, any>; llmOptions?: any; title: string; description: string }) {
  const [v, setV] = React.useState(values);
  React.useEffect(() => setV(values), [JSON.stringify(values)]);
  const dirty = JSON.stringify(v) !== JSON.stringify(values);
  const help = HELP.settings as Record<string, React.ReactNode>;
  const save = useApiMutation(() => api.put(`/api/settings/${section}`, { values: v }), { invalidate: [["settings"]], success: `${title} saved` });
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </div>
        <Button size="sm" disabled={!dirty || save.isPending} onClick={() => save.mutate(undefined)}><Save /> Save</Button>
      </CardHeader>
      <CardContent className="grid gap-3 sm:grid-cols-2">
        {Object.entries(v).map(([k, val]) => {
          const choices = section === "llm" && k === "provider" ? llmOptions?.providers : CHOICES[`${section}.${k}`];
          if (typeof val === "boolean")
            return (
              <label key={k} className="flex items-center gap-2 text-[13px] text-slate-700 sm:col-span-2">
                <Switch checked={val} onCheckedChange={(x) => setV({ ...v, [k]: x })} /> {humanize(k)}
                {help[`${section}.${k}`] && <InfoTip label={humanize(k)} content={help[`${section}.${k}`]} />}
              </label>
            );
          if (choices)
            return (
              <Field key={k} label={humanize(k)} info={help[`${section}.${k}`]}>
                <NativeSelect value={String(val)} onChange={(e) => setV({ ...v, [k]: e.target.value })}>
                  {choices.map((c: string) => <option key={c}>{c}</option>)}
                </NativeSelect>
              </Field>
            );
          return (
            <Field key={k} label={humanize(k)} info={help[`${section}.${k}`]} hint={section === "llm" && k === "model" ? `Blank = provider default (${Object.entries(llmOptions?.default_models ?? {}).map(([p, m]) => `${p}: ${m}`).join(", ")})` : undefined}>
              <Input type={typeof val === "number" ? "number" : "text"} step="any" value={val ?? ""} onChange={(e) => setV({ ...v, [k]: typeof val === "number" ? Number(e.target.value) : e.target.value })} />
            </Field>
          );
        })}
      </CardContent>
    </Card>
  );
}

function Flag({ ok, label }: { ok: boolean; label: string }) {
  return (
    <div className="flex items-center gap-2 text-[13px]">
      {ok ? <CheckCircle2 className="size-4 text-green-600" /> : <XCircle className="size-4 text-slate-400" />}
      <span className={ok ? "text-slate-800" : "text-slate-500"}>{label}</span>
    </div>
  );
}

function DomainsCard() {
  const q = useQuery({ queryKey: ["domains"], queryFn: () => api.get<any[]>("/api/domains") });
  const toggle = useApiMutation((d: { key: string; enabled: boolean }) => api.post(`/api/domains/${d.key}/enabled`, { enabled: d.enabled }),
    { invalidate: [["domains"]], success: (r: any) => `${r.name} ${r.enabled ? "enabled" : "disabled"}` });
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Domains</CardTitle>
          <CardDescription>A disabled domain is not used to scope questions and its capabilities do not run.</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-2">
        {(q.data ?? []).map((d) => (
          <label key={d.key} className="flex items-center gap-2 text-[13px] text-slate-700">
            <Switch checked={d.enabled} aria-label={`${d.name} enabled`} onCheckedChange={(x) => toggle.mutate({ key: d.key, enabled: x })} />
            {d.name} <span className="text-[11px] text-muted-foreground">{d.capability_count} capabilities</span>
          </label>
        ))}
      </CardContent>
    </Card>
  );
}

export default function SettingsPage() {
  const q = useSettings();
  const fb = useQuery({ queryKey: ["feedback-summary"], queryFn: () => api.get<any>("/api/feedback/summary") });
  const s = q.data;
  return (
    <>
      <PageHeader icon={<Settings className="size-4" />} title="Settings" description="Platform configuration. Secrets are configured through environment variables and only their presence is shown." />
      <PageBody>
        {q.isLoading && <Loading rows={6} />}
        {q.error && <ErrorState error={q.error} />}
        {s && (
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
            <div className="space-y-4">
              {SECTIONS.filter((x) => s.sections[x.key]).map((x) => (
                <SectionForm key={x.key} section={x.key} values={s.sections[x.key]} llmOptions={s.llm_options} title={x.title} description={x.description} />
              ))}
            </div>
            <div className="space-y-4">
              <DomainsCard />
              <Card>
                <CardHeader><CardTitle className="flex items-center gap-2"><KeyRound className="size-4" /> Environment</CardTitle></CardHeader>
                <CardContent className="space-y-2">
                  <Flag ok={s.environment.anthropic_api_key_configured} label="ANTHROPIC_API_KEY set" />
                  <Flag ok={s.environment.openai_api_key_configured} label="OPENAI_API_KEY set" />
                  <Flag ok={s.environment.openrouter_api_key_configured} label="OPENROUTER_API_KEY set" />
                  <Flag ok={s.environment.smtp_password_configured} label="SMTP_PASSWORD set" />
                  <div className="pt-2">
                    <KeyValue items={[
                      ["LLM in use", <span>{s.llm_resolved.provider} · {s.llm_resolved.model} {s.llm_resolved.live ? <Badge variant="green">live</Badge> : <Badge variant="amber">local dev mock</Badge>}</span>],
                      ["Email mode (env)", s.environment.email_mode_env],
                      ["App database", <span className="font-mono text-[11px]">{s.environment.database}</span>],
                      ["Analytics database", <span className="font-mono text-[11px]">{s.environment.analytics_database}</span>],
                      ["Environment", s.environment.environment],
                    ]} />
                  </div>
                  {!s.llm_resolved.live && <p className="rounded-md bg-amber-50 p-2 text-xs text-amber-900">No LLM key is configured, so the agent uses a deterministic local model for intent parsing, narrative and hypotheses. Set ANTHROPIC_API_KEY or OPENAI_API_KEY in the backend environment and restart to use a live model.</p>}
                </CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle>Data providers</CardTitle></CardHeader>
                <CardContent className="space-y-1.5">
                  {(s.data_providers ?? []).map((p: any) => <Flag key={p.name} ok={p.configured} label={`${p.label}${p.configured ? "" : " (integration point, not configured)"}`} />)}
                </CardContent>
              </Card>
              {fb.data && (
                <Card>
                  <CardHeader><CardTitle>Analyst feedback</CardTitle></CardHeader>
                  <CardContent>{Object.keys(fb.data).length ? <pre className="max-h-64 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(fb.data, null, 2)}</pre> : <p className="text-xs text-muted-foreground">No feedback yet. Ratings on insight cards are summarised here.</p>}</CardContent>
                </Card>
              )}
            </div>
          </div>
        )}
      </PageBody>
    </>
  );
}
