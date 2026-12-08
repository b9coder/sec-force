import * as React from "react";
import { AnalysisPanel, GovernanceDetails, governanceCount } from "@shared/components/analysis/AnalysisPanel";
import { CsvButton, RecordsView } from "@shared/components/analysis/RecordsView";
import { DomainScopeBanner, PlanDetails, planCount } from "@shared/components/analysis/PlanAndScope";
import { ExecutionTrailPanel } from "@shared/components/analysis/ExecutionTrail";
import { Link } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Bot, Check, CheckCircle2, ChevronDown, CircleDashed, ClipboardList, Footprints, ListChecks, Database, GitBranch, Layers, ListTree, Loader2, Network, Play, ShieldAlert, Sparkles, X } from "lucide-react";
import type { ChatMessage, Insight } from "@shared/types";
import { Badge, Button, Section } from "@shared/components/ui";
import { DataTable, DomainBadge, SqlBlock } from "@shared/components/common";
import { InsightList } from "@shared/components/insights/InsightCard";
import { ExplorationViewCard } from "@shared/components/exploration/ExplorationViews";
import { SecurityContextPanel } from "@shared/components/context/SecurityContext";
import { DrilldownPanel } from "@shared/components/investigation/SignalDrilldown";
import { cn, msToHuman } from "@shared/lib/utils";
import { AppLink } from "@shared/lib/apps";

/* ------------------------------------------------------------------ live streaming state */
export interface LiveState {
  investigationId?: string;
  llm?: string;
  nodes: { node: string; title: string; status: "running" | "done" | string; summary?: string; duration_ms?: number }[];
  capabilities: { id: string; name: string; status: string; signals?: number; step?: string }[];
  tokens: string;
  approval?: any;
}
export const emptyLive = (): LiveState => ({ nodes: [], capabilities: [], tokens: "" });

export function reduceLive(s: LiveState, event: string, d: any): LiveState {
  switch (event) {
    case "investigation":
      return { ...s, investigationId: d.id, llm: d.llm?.provider ? `${d.llm.provider}${d.llm.model ? ` · ${d.llm.model}` : ""}` : undefined };
    case "node_start":
      return { ...s, nodes: [...s.nodes, { node: d.node, title: d.title, status: "running" }] };
    case "node_end":
      return { ...s, nodes: s.nodes.map((n) => (n.node === d.node && n.status === "running" ? { ...n, status: d.status ?? "ok", summary: d.summary, duration_ms: d.duration_ms } : n)) };
    case "capability_start":
      return { ...s, capabilities: [...s.capabilities, { id: d.id, name: d.name, status: "running" }] };
    case "playbook_step":
      return { ...s, capabilities: s.capabilities.map((c) => (c.id === d.capability_id && c.status === "running" ? { ...c, step: d.name } : c)) };
    case "capability_end":
      return { ...s, capabilities: s.capabilities.map((c) => (c.id === d.id ? { ...c, status: d.status ?? "ok", signals: d.signals, step: undefined } : c)) };
    case "token":
      return { ...s, tokens: s.tokens + (d.text ?? "") };
    case "approval_required":
      return { ...s, approval: d };
    default:
      return s;
  }
}

export function LiveProgress({ live }: { live: LiveState }) {
  return (
    <div className="flex gap-3">
      <AgentAvatar />
      <div className="min-w-0 flex-1 space-y-3">
        <div className="rounded-lg border bg-white p-3.5 shadow-[var(--shadow-card)]">
          <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="size-3.5 animate-spin text-blue-600" />
            Investigating{live.llm ? ` · ${live.llm}` : ""}
          </div>
          <ol className="space-y-1">
            {live.nodes.map((n, i) => (
              <li key={i} className="flex items-start gap-2 text-[12.5px]">
                {n.status === "running" ? <Loader2 className="mt-0.5 size-3.5 animate-spin text-blue-600" /> : n.status === "error" ? <X className="mt-0.5 size-3.5 text-red-600" /> : <Check className="mt-0.5 size-3.5 text-green-600" />}
                <span className="font-medium text-slate-700">{n.title}</span>
                {n.summary && <span className="truncate text-slate-500">· {n.summary}</span>}
              </li>
            ))}
          </ol>
          {live.capabilities.length > 0 && (
            <div className="mt-3 grid gap-1.5 sm:grid-cols-2">
              {live.capabilities.map((c) => (
                <div key={c.id} className="flex items-center gap-2 rounded-md border bg-slate-50 px-2.5 py-1.5 text-xs">
                  {c.status === "running" ? <Loader2 className="size-3.5 animate-spin text-blue-600" /> : <CheckCircle2 className="size-3.5 text-green-600" />}
                  <span className="font-mono text-[11px] text-slate-500">{c.id}</span>
                  <span className="truncate text-slate-700">{c.name}</span>
                  <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">{c.status === "running" ? c.step ?? "starting" : `${c.signals ?? 0} signal(s)`}</span>
                </div>
              ))}
            </div>
          )}
        </div>
        {live.tokens && (
          <div className="prose-chat rounded-lg border bg-white px-4 py-3 text-[13.5px] text-slate-700">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{live.tokens}</ReactMarkdown>
          </div>
        )}
      </div>
    </div>
  );
}

function AgentAvatar() {
  return (
    <div className="grid size-7 shrink-0 place-items-center rounded-md bg-slate-900 text-white">
      <Bot className="size-4" />
    </div>
  );
}

/* ------------------------------------------------------------------ persisted assistant message */
export function AssistantMessage({
  message,
  busy,
  isLast,
  onFollowUp,
  onApprove,
  onInvestigate,
}: {
  message: ChatMessage;
  busy: boolean;
  isLast: boolean;
  onFollowUp: (q: string) => void;
  onApprove: (investigationId: string, approved: boolean) => void;
  /** investigate one signal further, by id (the signal card's Investigate action, a clarification option) */
  onInvestigate?: (signalId: string, title: string) => void;
}) {
  const m = message.meta ?? {};
  const insights: Insight[] = m.insights ?? [];
  const confirmed = insights.filter((i) => i.classification !== "hypothesis" && !i.complementary);
  // material outcomes from another analytical perspective than the one asked (e.g. a prediction next to a descriptive answer)
  const also = insights.filter((i) => i.classification !== "hypothesis" && i.complementary);
  const hypotheses = insights.filter((i) => i.classification === "hypothesis");
  const awaiting = m.status === "awaiting_approval";
  // data requests: the records summary, then the records table, then the additional analysis
  const records = (m.analysis?.views ?? []).map((v: any, i: number) => ({ v, i })).filter(({ v }) => v?.kind === "records");
  const [head, rest] = splitAnalysis(message.content ?? "");
  // expansions to other domains are offered in the domain banner, as an explicit choice
  const offered = new Set((m.cross_domain_suggestions ?? []).map((s) => s.question));
  const drill = m.drilldown;
  // clarification options are shown as signal buttons in the drill-down panel
  const followUps = drill?.clarify ? [] : (m.follow_ups ?? []).filter((q) => !offered.has(q));
  const investigate = onInvestigate && !busy ? (i: Insight) => onInvestigate(i.id!, i.title) : undefined;
  return (
    <div className="flex gap-3">
      <AgentAvatar />
      <div className="min-w-0 flex-1 space-y-3">
        {message.content && !awaiting && (
          <div className="prose-chat rounded-lg border bg-white px-4 py-3 text-[13.5px] text-slate-700 shadow-[var(--shadow-card)]">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{records.length ? head : message.content}</ReactMarkdown>
          </div>
        )}

        {!awaiting && records.map(({ v, i }) => <RecordsView key={i} view={v} index={i} investigationId={m.investigation_id ?? message.investigation_id} />)}

        {!awaiting && records.length > 0 && rest && (
          <div className="prose-chat rounded-lg border bg-white px-4 py-3 text-[13.5px] text-slate-700 shadow-[var(--shadow-card)]">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{rest}</ReactMarkdown>
          </div>
        )}

        {awaiting && m.investigation_id && (
          <div className="rounded-lg border border-violet-200 bg-violet-50/50 p-4">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-violet-900">
              <ShieldAlert className="size-4" /> Review the investigation plan before it runs
            </div>
            <PlanTable plan={m.plan} />
            {m.plan?.plan_id && (
              <p className="mt-2 text-xs text-violet-900">
                {m.plan.category && <>A {m.plan.category} plan. </>}
                <Link className="font-medium underline" to={`/plans/${m.plan.plan_id}`}>Open the plan</Link> to inspect pinned versions or revise it in plain language before approving.
              </p>
            )}
            <div className="mt-3 flex gap-2">
              <Button size="sm" disabled={busy || !isLast} onClick={() => onApprove(m.investigation_id!, true)}>
                <Play /> Approve and run
              </Button>
              <Button size="sm" variant="outline" disabled={busy || !isLast} onClick={() => onApprove(m.investigation_id!, false)}>
                <X /> Reject
              </Button>
            </div>
          </div>
        )}

        {drill && <DrilldownPanel drilldown={drill} busy={busy} onInvestigate={onInvestigate} />}

        {!awaiting && <AnalysisPanel analysis={m.analysis} governance={false} />}

        {(m.views ?? []).map((v, i) => (
          <ExplorationViewCard key={i} view={v} onAsk={onFollowUp} busy={busy} />
        ))}

        {m.adhoc && <AdhocResult adhoc={m.adhoc} />}

        {!awaiting && !m.views?.length && <SecurityContextPanel block={m.analysis?.security_context} />}

        {drill?.signal && (confirmed.length > 0 || hypotheses.length > 0) && (
          <div className="flex items-center gap-2 pt-1 text-xs font-semibold uppercase tracking-wide text-slate-500">New signals found in this investigation</div>
        )}
        {confirmed.length > 0 && <InsightList insights={confirmed} expandFirst={!drill} onInvestigate={investigate} />}
        {also.length > 0 && (
          <div className="space-y-2" data-testid="complementary-outcomes">
            <div className="flex items-center gap-2 pt-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
              <Layers className="size-3.5" /> Also worth knowing: other analytical perspectives
            </div>
            <InsightList insights={also} onInvestigate={investigate} />
          </div>
        )}
        {hypotheses.length > 0 && (
          <div className="space-y-2">
            <div className="flex items-center gap-2 pt-1 text-xs font-semibold uppercase tracking-wide text-violet-700">
              <Sparkles className="size-3.5" /> Cross-domain hypotheses to validate
            </div>
            <InsightList insights={hypotheses} onInvestigate={investigate} />
          </div>
        )}

        {(m.errors?.length ?? 0) > 0 && (
          <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            {m.errors!.length} step(s) reported issues: {m.errors!.slice(0, 3).join("; ")}
          </div>
        )}

        {/* how the answer was produced: one compact row of toggles instead of three full-width panels */}
        <DetailsBar
          items={[
            answerDetail(message),
            !awaiting && m.plan_view && (m.plan_view.steps?.length || m.plan_view.domain_scope)
              ? { key: "plan", label: "Analytical plan", icon: <ListChecks />, count: planCount(m.plan_view), content: <PlanDetails plan={m.plan_view} /> }
              : null,
            !awaiting && m.has_trail && (m.investigation_id ?? message.investigation_id)
              ? { key: "trail", label: "Execution trail", icon: <Footprints />, content: <ExecutionTrailPanel investigationId={m.investigation_id ?? message.investigation_id} /> }
              : null,
            !awaiting && m.analysis?.category
              ? { key: "governance", label: "How this was governed", icon: <ClipboardList />, count: governanceCount(m.analysis), content: <GovernanceDetails analysis={m.analysis} /> }
              : null,
          ]}
        />

        {/* domain scope and the option to expand into related domains, after the findings it refers to */}
        {!awaiting && (
          <DomainScopeBanner scope={m.domain_scope} suggestions={m.cross_domain_suggestions} onExpand={onFollowUp} busy={busy} isLast={isLast} />
        )}

        {isLast && followUps.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {followUps.map((q) => (
              <button key={q} disabled={busy} onClick={() => onFollowUp(q)} className="rounded-full border border-blue-200 bg-white px-3 py-1 text-xs text-blue-700 hover:bg-blue-50 disabled:opacity-50">
                {q}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

const ANALYSIS_HEADING = /\n\n\*\*Additional analysis[^*\n]*\*\*\n/;
export function splitAnalysis(content: string): [string, string] {
  const m = ANALYSIS_HEADING.exec(content);
  return !m ? [content, ""] : [content.slice(0, m.index), content.slice(m.index + 2)];
}

function PlanTable({ plan }: { plan: any }) {
  if (!plan) return null;
  return (
    <div className="mt-2 space-y-2 text-xs text-slate-700">
      <div className="flex flex-wrap gap-3">
        <span>~{plan.estimated_queries} governed queries (budget {plan.query_budget})</span>
        <span>Row limit {plan.row_limit}</span>
        {plan.lookback_days && <span>Lookback {plan.lookback_days} days</span>}
        {plan.cross_domain && <span>Cross-domain discovery on</span>}
      </div>
      {plan.adhoc ? (
        <p>No catalogued capability matched. The agent will run a validated, read-only ad-hoc query over the ontology.</p>
      ) : (
        <DataTable columns={["capability_id", "capability", "playbook", "steps", "sql_steps"]} rows={plan.steps ?? []} />
      )}
    </div>
  );
}

interface Detail {
  key: string;
  label: string;
  icon: React.ReactNode;
  count?: string;
  content: React.ReactNode;
}

/** Collapsed details of an answer as one row of small toggles; the chosen one opens below the row. */
function DetailsBar({ items }: { items: (Detail | null | false | undefined)[] }) {
  const list = items.filter(Boolean) as Detail[];
  const [open, setOpen] = React.useState<string | null>(null);
  if (!list.length) return null;
  const cur = list.find((d) => d.key === open);
  return (
    <div data-testid="answer-details" className="rounded-lg border bg-white">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 px-3 py-1.5">
        {list.map((d) => (
          <button
            key={d.key}
            type="button"
            aria-expanded={open === d.key}
            title={d.count ? `${d.label}: ${d.count}` : d.label}
            onClick={() => setOpen(open === d.key ? null : d.key)}
            className={cn("inline-flex items-center gap-1 text-[11.5px] hover:text-slate-900 [&_svg]:size-3.5 [&_svg]:shrink-0", open === d.key ? "text-slate-900" : "text-slate-500")}
          >
            {d.icon}
            <span className="font-medium">{d.label}</span>
            <ChevronDown className={cn("transition-transform", open !== d.key && "-rotate-90")} />
          </button>
        ))}
      </div>
      {cur && <div className="border-t px-4 py-3">{cur.content}</div>}
    </div>
  );
}

function answerDetail(message: ChatMessage): Detail | null {
  const m = message.meta ?? {};
  if (m.views?.length) return explorationDetail(message);
  const hasAny = m.domains?.length || m.entities?.length || m.capabilities?.length;
  if (!hasAny) return null;
  return {
    key: "answer",
    label: "How the agent answered",
    icon: <ListTree />,
    count: [m.capabilities?.length ? `${m.capabilities.length} capabilities` : null, m.query_count ? `${m.query_count} queries` : null, m.duration_ms ? msToHuman(m.duration_ms) : null].filter(Boolean).join(" · "),
    content: (
        <div className="space-y-3 text-xs">
          <Row icon={<Layers />} label="Domains">
            <div className="flex flex-wrap gap-1">
              {(m.domains ?? []).map((d) => (
                <DomainBadge key={d.key} domain={d.key} />
              ))}
            </div>
          </Row>
          <Row icon={<Network />} label="Entities resolved">
            <div className="flex flex-wrap gap-1">
              {(m.entities ?? []).map((e) => (
                <Badge key={e.key} variant={e.is_custom ? "violet" : "outline"} title={`matched on “${e.matched_on}”`}>
                  {e.name}
                  <span className="text-slate-400">· {e.matched_on}</span>
                </Badge>
              ))}
            </div>
          </Row>
          {(m.relationships?.length ?? 0) > 0 && (
            <Row icon={<GitBranch />} label="Relationships">
              <div className="flex flex-wrap gap-1">
                {m.relationships!.map((r) => (
                  <Badge key={r.key} variant={r.cross_domain ? "violet" : "secondary"}>
                    {r.source} <span className="text-blue-700">{r.name}</span> {r.target}
                  </Badge>
                ))}
              </div>
            </Row>
          )}
          <Row icon={<CircleDashed />} label="Capabilities">
            <div className="flex flex-wrap gap-1">
              {(m.capabilities ?? []).map((c) => (
                <AppLink key={c.id} to={`/admin/catalog/${c.id}`}>
                  <Badge variant="blue" title={c.why}>
                    {c.id} · {c.name}
                  </Badge>
                </AppLink>
              ))}
              {(m.blocked_capabilities ?? []).map((c) => (
                <Badge key={c.id} variant="amber" title={c.reason}>
                  {c.id} blocked: {c.reason}
                </Badge>
              ))}
              {!m.capabilities?.length && <span className="text-muted-foreground">None matched; ad-hoc analysis used.</span>}
            </div>
          </Row>
          <Row icon={<Database />} label="Data sources">
            <span className="text-slate-600">{(m.data_sources ?? []).join(", ") || "—"}</span>
          </Row>
          {m.investigation_id && (
            <Link to={`/investigations/${m.investigation_id}`} className="inline-block text-blue-700 hover:underline">
              Open full investigation trace →
            </Link>
          )}
        </div>
    ),
  };
}

function explorationDetail(message: ChatMessage): Detail {
  const m = message.meta ?? {};
  const plan = m.plan ?? {};
  const label = { rank: "Enterprise-wide ranking", drilldown: "Drill-down", compare: "Comparison" }[plan.action as string] ?? "Exploration";
  return {
    key: "answer",
    label: "How the agent answered",
    icon: <ListTree />,
    count: [label, m.query_count ? `${m.query_count} queries` : null, m.duration_ms ? msToHuman(m.duration_ms) : null].filter(Boolean).join(" · "),
    content: (
        <div className="space-y-3 text-xs">
          {!m.plan_view && <Row icon={<Layers />} label="Plan">
            <ol className="space-y-1">
              {(plan.steps ?? []).map((s: any, i: number) => (
                <li key={i} className="flex items-center gap-2">
                  <Badge variant={s.type === "python" ? "violet" : "blue"}>{s.type === "python" ? "pandas" : s.type}</Badge>
                  <span className="text-slate-700">{s.name}</span>
                </li>
              ))}
            </ol>
          </Row>}
          {m.focus?.names?.length ? (
            <Row icon={<Network />} label="In focus now">
              <span className="text-slate-600">
                {m.focus.names.join(", ")} <span className="text-muted-foreground">(“these”, “it” or “the second one” in your next question refer to these)</span>
              </span>
            </Row>
          ) : null}
          <Row icon={<Database />} label="Data sources">
            <span className="text-slate-600">{(m.data_sources ?? []).join(", ") || "—"}</span>
          </Row>
          {m.investigation_id && (
            <Link to={`/investigations/${m.investigation_id}`} className="inline-block text-blue-700 hover:underline">
              Open full investigation trace →
            </Link>
          )}
        </div>
    ),
  };
}

function Row({ icon, label, children }: { icon: React.ReactNode; label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-3">
      <div className="flex w-36 shrink-0 items-center gap-1.5 text-muted-foreground [&_svg]:size-3.5">
        {icon}
        {label}
      </div>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

function AdhocResult({ adhoc }: { adhoc: NonNullable<ChatMessage["meta"]["adhoc"]> }) {
  return (
    <div className={cn("overflow-hidden rounded-lg border bg-white shadow-[var(--shadow-card)]")}>
      <div className="flex flex-wrap items-center gap-2 px-4 pt-3 pb-2">
        <Badge variant="blue">Ad-hoc analysis</Badge>
        {adhoc.kind === "dataset_query" && (
          <Badge variant="secondary" title="Typed query over the dataset, compiled from the ontology: no SQL written by the model">
            {adhoc.output ?? "query"} of {adhoc.dataset}
          </Badge>
        )}
        {adhoc.kind === "generated_sql" && adhoc.last_resort && (
          <Badge variant="secondary" title={`No dataset query: ${adhoc.last_resort}`}>
            generated SQL (last resort)
          </Badge>
        )}
        {adhoc.relationship && (
          <Badge variant={adhoc.relationship.is_custom ? "violet" : "secondary"}>
            via {adhoc.relationship.source} <span className="text-blue-700">{adhoc.relationship.name}</span> {adhoc.relationship.target}
            {adhoc.relationship.is_custom ? " (custom)" : ""}
          </Badge>
        )}
        <span className="ml-auto text-[11px] text-muted-foreground">{adhoc.row_count ?? adhoc.rows?.length ?? 0} rows</span>
        <CsvButton name={adhoc.explanation ? "ad-hoc-analysis" : "query-results"} columns={adhoc.columns ?? undefined} rows={adhoc.rows ?? []} />
      </div>
      {adhoc.explanation && <p className="px-4 pb-2 text-[13px] text-slate-600">{adhoc.explanation}</p>}
      {adhoc.errors?.length ? <p className="px-4 pb-2 text-xs text-red-700">{adhoc.errors.join("; ")}</p> : null}
      <div className="px-4 pb-3">
        {adhoc.aggregate?.rows?.length ? (
          <div className="mb-2">
            <DataTable columns={adhoc.aggregate.columns} rows={adhoc.aggregate.rows} maxRows={15} />
          </div>
        ) : null}
        <DataTable columns={adhoc.columns ?? []} rows={adhoc.rows ?? []} maxRows={15} />
      </div>
      <div className="border-t">
        {adhoc.sql && (
          <Section title="SQL executed (validated, read-only)" icon={<Database />}>
            <SqlBlock sql={adhoc.sql} />
            {adhoc.aggregate?.sql && (
              <div className="mt-2">
                <SqlBlock sql={adhoc.aggregate.sql} title="Aggregate" />
              </div>
            )}
          </Section>
        )}
      </div>
    </div>
  );
}
