import * as React from "react";
import { Link } from "react-router-dom";
import { Check, CircleDashed, Code2, Database, Layers, Minus, Plus, X } from "lucide-react";
import type { CrossDomainSuggestion, DomainScope, PlanView } from "@shared/types";
import { Badge } from "@shared/components/ui";
import { msToHuman } from "@shared/lib/utils";
import { AppLink } from "@shared/lib/apps";

const BY: Record<string, string> = {
  default: "narrowest relevant domain",
  question: "your question names several domains",
  user_approval: "expanded with your approval",
  follow_up: "kept from the previous answer",
  picker: "selected in the domain picker",
  job: "configured for this job",
};

/** "Security Operations (SOC)" -> "SOC"; names without an abbreviation stay as they are. */
const short = (n: string) => n.match(/\(([^)]+)\)\s*$/)?.[1] ?? n;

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
    <div data-testid="domain-scope" className="flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-lg border bg-white px-3 py-1.5 text-xs">
      <span className="inline-flex items-center gap-1.5" title={scope.reason}>
        <Layers className="size-3.5 text-slate-500" />
        <span className="font-medium text-slate-700">{cross ? "Cross-domain" : "Domain"}</span>
      </span>
      {scope.domains.map((d) => (
        <Badge key={d} variant={d === scope.primary ? "blue" : "violet"} title={scope.reason}>
          {name(scope, d)}
        </Badge>
      ))}
      <span className="text-slate-400" title={scope.reason}>
        · {BY[scope.requested_by] ?? scope.requested_by}
      </span>
      {!cross && sugg.length > 0 && (
        <>
          <span className="ml-1 border-l pl-3 text-slate-500" title="Related domains were not analysed. Cross-domain analysis runs only if you choose it.">
            Expand to:
          </span>
          {sugg.map((s) => (
            <button
              key={s.domain}
              type="button"
              aria-label={`Expand to ${s.domain_name}`}
              title={`${s.domain_name}: ${s.why}` + (s.path ? `\nVia: ${s.path}` : "")}
              disabled={busy || !isLast}
              onClick={() => onExpand(s.question)}
              className="inline-flex items-center gap-0.5 rounded-full border border-violet-200 bg-violet-50 px-2 py-0.5 text-[11px] font-medium text-violet-800 hover:bg-violet-100 disabled:opacity-50"
            >
              <Plus className="size-3" /> {short(s.domain_name)}
            </button>
          ))}
        </>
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

/** One-line summary of the analytical plan. */
export function planCount(plan: PlanView): string {
  return [`${plan.steps.length} steps`, plan.uses_python ? "Python" : null, plan.domain_scope?.mode === "cross" ? "cross-domain" : "single domain"]
    .filter(Boolean)
    .join(" · ");
}

/** The analytical plan as executed: domain scope, data sources, ordered steps (and their playbook steps), and where Python ran. */
export function PlanDetails({ plan }: { plan: PlanView }) {
  return (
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
        <AppLink to={`/plans/${plan.plan_id}`} className="inline-block text-blue-700 hover:underline">
          Open the plan with pinned versions and step outputs →
        </AppLink>
      )}
    </div>
  );
}
