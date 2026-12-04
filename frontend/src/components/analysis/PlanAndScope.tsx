import * as React from "react";
import { Link } from "react-router-dom";
import { Check, CircleDashed, Code2, Database, Layers, ListChecks, Minus, Plus, X } from "lucide-react";
import type { CrossDomainSuggestion, DomainScope, PlanView } from "@/types";
import { Badge, Section } from "@/components/ui";
import { msToHuman } from "@/lib/utils";

const BY: Record<string, string> = {
  default: "narrowest relevant domain",
  question: "your question names several domains",
  user_approval: "expanded with your approval",
  follow_up: "kept from the previous answer",
  picker: "selected in the domain picker",
  job: "configured for this job",
};

const name = (scope: DomainScope, key: string | null | undefined) => (key ? scope.names?.[key] ?? key : "");

/**
 * Which domain(s) the answer used and why. For a single-domain answer, the other domains its findings connect to are
 * offered as an explicit choice: nothing outside the domain is queried until the user picks one.
 */
export function DomainScopeBanner({
  scope,
  suggestions,
  onExpand,
  busy,
  isLast,
}: {
  scope?: DomainScope | null;
  suggestions?: CrossDomainSuggestion[];
  onExpand: (question: string) => void;
  busy: boolean;
  isLast: boolean;
}) {
  if (!scope?.domains?.length) return null;
  const cross = scope.mode === "cross";
  const sugg = suggestions ?? [];
  return (
    <div data-testid="domain-scope" className="rounded-lg border bg-white px-3.5 py-2.5 text-xs shadow-[var(--shadow-card)]">
      <div className="flex flex-wrap items-center gap-2">
        <Layers className="size-3.5 text-slate-500" />
        <span className="font-medium text-slate-700">{cross ? "Cross-domain analysis" : "Domain"}</span>
        {scope.domains.map((d) => (
          <Badge key={d} variant={d === scope.primary ? "blue" : "violet"}>
            {name(scope, d)}
          </Badge>
        ))}
        <span className="text-slate-500">· {BY[scope.requested_by] ?? scope.requested_by}</span>
      </div>
      <p className="mt-1 text-[11.5px] text-slate-500">{scope.reason}</p>
      {!cross && sugg.length > 0 && (
        <div className="mt-2 border-t pt-2">
          <div className="mb-1 text-[11.5px] text-slate-600">
            Related domains (not analysed). Cross-domain analysis runs only if you choose it:
          </div>
          <div className="flex flex-wrap gap-2">
            {sugg.map((s) => (
              <button
                key={s.domain}
                type="button"
                title={s.why + (s.path ? `\nVia: ${s.path}` : "")}
                disabled={busy || !isLast}
                onClick={() => onExpand(s.question)}
                className="inline-flex items-center gap-1 rounded-full border border-violet-200 bg-violet-50 px-2.5 py-1 text-[11.5px] font-medium text-violet-800 hover:bg-violet-100 disabled:opacity-50"
              >
                <Plus className="size-3" /> Expand to {s.domain_name}
              </button>
            ))}
          </div>
          <ul className="mt-1.5 space-y-0.5 text-[11px] text-slate-500">
            {sugg.map((s) => (
              <li key={s.domain}>{s.why}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

const KIND_LABEL: Record<string, string> = {
  capability: "capability",
  query: "query",
  metric: "metric",
  relationship: "relationship",
  validate: "validate",
  llm: "LLM",
  python: "Python",
  sql: "SQL",
  gap: "gap",
  respond: "respond",
};

function StatusIcon({ status }: { status: string }) {
  if (status === "completed") return <Check className="size-3.5 text-green-600" />;
  if (status === "failed") return <X className="size-3.5 text-red-600" />;
  if (status === "skipped" || status === "cancelled") return <Minus className="size-3.5 text-slate-400" />;
  return <CircleDashed className="size-3.5 text-slate-400" />;
}

/** The analytical plan as executed: domain scope, data sources, ordered steps (and their playbook steps), and where Python ran. */
export function AnalyticalPlan({ plan }: { plan?: PlanView | null }) {
  if (!plan || (!plan.steps?.length && !plan.domain_scope)) return null;
  return (
    <div data-testid="analytical-plan" className="overflow-hidden rounded-lg border bg-white px-3.5">
      <Section
        title="Analytical plan"
        icon={<ListChecks className="size-3.5" />}
        count={[`${plan.steps.length} steps`, plan.uses_python ? "Python" : null, plan.domain_scope?.mode === "cross" ? "cross-domain" : "single domain"]
          .filter(Boolean)
          .join(" · ")}
      >
        <div className="space-y-3 text-xs">
          {plan.scope_text && (
            <div className="flex gap-2">
              <Layers className="mt-0.5 size-3.5 shrink-0 text-slate-400" />
              <span className="text-slate-700">{plan.scope_text}</span>
            </div>
          )}
          <div className="flex gap-2">
            <Database className="mt-0.5 size-3.5 shrink-0 text-slate-400" />
            <div className="flex flex-wrap gap-1">
              {(plan.data_sources ?? []).map((t) => (
                <Badge key={t} variant="outline" className="font-mono">
                  {t}
                </Badge>
              ))}
              {!plan.data_sources?.length && <span className="text-muted-foreground">No data sources</span>}
            </div>
          </div>
          <ol className="space-y-1.5">
            {plan.steps.map((s, i) => (
              <li key={s.id ?? i}>
                <div className="flex items-start gap-2">
                  <span className="mt-0.5 w-4 shrink-0 text-right tabular-nums text-slate-400">{i + 1}.</span>
                  <StatusIcon status={s.status} />
                  <Badge variant={s.kind === "python" ? "violet" : s.kind === "relationship" ? "amber" : "secondary"}>{KIND_LABEL[s.kind] ?? s.kind}</Badge>
                  <span className="min-w-0 flex-1 text-slate-700">{s.title}</span>
                  {s.python && s.kind !== "python" && (
                    <Badge variant="violet" title="This step runs Python (pandas) analysis">
                      <Code2 className="size-3" /> Python
                    </Badge>
                  )}
                  {s.duration_ms ? <span className="shrink-0 text-slate-400">{msToHuman(s.duration_ms)}</span> : null}
                </div>
                {s.steps?.length > 0 && (
                  <div className="ml-12 mt-1 flex flex-wrap gap-1">
                    {s.steps.map((x, j) => (
                      <span key={j} className="inline-flex items-center gap-1 rounded border bg-slate-50 px-1.5 py-0.5 text-[11px] text-slate-600" title={x.type}>
                        <span className={x.python ? "font-medium text-violet-700" : "text-slate-400"}>{x.python ? "Python" : x.type}</span>
                        {x.name}
                      </span>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ol>
          {plan.uses_python && plan.python_note && <p className="text-[11px] text-slate-500">{plan.python_note}</p>}
          {plan.plan_id && (
            <Link to={`/plans/${plan.plan_id}`} className="inline-block text-blue-700 hover:underline">
              Open the plan with pinned versions and step outputs →
            </Link>
          )}
        </div>
      </Section>
    </div>
  );
}
