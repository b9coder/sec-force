/* One ordered trail of how the agent answered: the question, the domain, the context, the capabilities, the plan,
   every query and Python step it ran, the signals it found and the answer it gave (agent/secforce_agent/agents/trail.py). */
import * as React from "react";
import { Check, ChevronRight, Code2, Database, Download, FileCode2, Minus, Radar, Workflow, X } from "lucide-react";
import type { ExecutionTrail as Trail, TrailNode, TrailQuery, TrailRun, TrailStage, TrailStep } from "@shared/types";
import { Badge, Button } from "@shared/components/ui";
import { ClassificationBadge, SeverityBadge, SqlBlock, StatusBadge } from "@shared/components/common";
import { cn, msToHuman } from "@shared/lib/utils";
import { useInvestigationTrail } from "@shared/hooks/queries";

const OpenAll = React.createContext<{ all: boolean | null }>({ all: null });

/** A collapsible row whose state follows "expand all" / "collapse all" until the user toggles it. */
function Fold({ head, children, defaultOpen = false, className, testId }: {
  head: React.ReactNode; children: React.ReactNode; defaultOpen?: boolean; className?: string; testId?: string;
}) {
  const { all } = React.useContext(OpenAll);
  const [open, setOpen] = React.useState(defaultOpen);
  React.useEffect(() => { if (all !== null) setOpen(all); }, [all]);
  return (
    <div className={className} data-testid={testId}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 text-left">
        <ChevronRight className={cn("size-3.5 shrink-0 text-slate-400 transition-transform", open && "rotate-90")} />
        <div className="min-w-0 flex-1">{head}</div>
      </button>
      {open && <div className="mt-2 pl-5">{children}</div>}
    </div>
  );
}

function Dot({ status }: { status: string }) {
  const ok = status === "ok" || status === "completed";
  const bad = status === "error" || status === "failed";
  return (
    <span className={cn("grid size-5 shrink-0 place-items-center rounded-full border-2 bg-white",
      ok ? "border-green-500 text-green-600" : bad ? "border-red-500 text-red-600" : "border-slate-300 text-slate-400")}>
      {ok ? <Check className="size-3" /> : bad ? <X className="size-3" /> : <Minus className="size-3" />}
    </span>
  );
}

function Json({ value, max = 260 }: { value: unknown; max?: number }) {
  if (value === null || value === undefined || (typeof value === "object" && !Object.keys(value as object).length)) return null;
  return <pre className="overflow-auto rounded-md bg-slate-50 p-2 text-[11px] leading-relaxed text-slate-700" style={{ maxHeight: max }}>{JSON.stringify(value, null, 2)}</pre>;
}

function Chips({ label, items }: { label: string; items?: (string | null | undefined)[] }) {
  const xs = (items ?? []).filter(Boolean) as string[];
  if (!xs.length) return null;
  return (
    <div className="flex flex-wrap items-baseline gap-1.5 text-[12px]">
      <span className="w-32 shrink-0 text-slate-500">{label}</span>
      {xs.map((x) => <span key={x} className="rounded border border-slate-200 bg-slate-50 px-1.5 py-px text-slate-700">{x}</span>)}
    </div>
  );
}

function Line({ label, children }: { label: string; children: React.ReactNode }) {
  if (children === null || children === undefined || children === "") return null;
  return (
    <div className="flex gap-1.5 text-[12px]">
      <span className="w-32 shrink-0 text-slate-500">{label}</span>
      <span className="min-w-0 flex-1 text-slate-800">{children}</span>
    </div>
  );
}

const QUERY_KIND: Record<string, string> = { api: "API call", mcp: "MCP tool call" };

function QueryBlock({ q, n }: { q: TrailQuery; n?: number }) {
  return (
    <div className="space-y-1">
      <SqlBlock sql={q.sql} title={`${n ? `${n}. ` : ""}${QUERY_KIND[q.kind ?? ""] ?? "SQL"} · ${q.purpose}`} maxHeight={220}
        meta={<span className={cn(q.status !== "ok" && "text-red-400")}>{q.status} · {q.rows ?? 0} rows · {q.duration_ms ?? 0} ms</span>} />
      {(q.tables?.length || (q.params && Object.keys(q.params).length)) ? (
        <p className="text-[11px] text-slate-500">
          {q.tables?.length ? <>Tables: {q.tables.join(", ")}. </> : null}
          {q.params && Object.keys(q.params).length ? <>Parameters: {Object.entries(q.params).map(([k, v]) => `${k}=${String(v)}`).join(", ")}</> : null}
        </p>
      ) : null}
      {q.errors?.length ? <p className="text-[11px] text-red-700">{q.errors.join("; ")}</p> : null}
    </div>
  );
}

function stepKind(st: TrailStep): { label: string; cls: string } {
  const ext = st.queries.find((q) => q.kind === "api" || q.kind === "mcp")?.kind;
  if (ext) return { label: ext === "api" ? "API" : "MCP", cls: "border-emerald-200 bg-emerald-50 text-emerald-800" };
  if (st.type === "sql" || st.type === "query" || st.type === "metric") return { label: "SQL", cls: "border-sky-200 bg-sky-50 text-sky-800" };
  if (st.type === "sandbox") return { label: "Python sandbox", cls: "border-violet-200 bg-violet-50 text-violet-800" };
  if (st.python) return { label: st.type === "llm" ? "LLM" : "Python", cls: "border-violet-200 bg-violet-50 text-violet-800" };
  return { label: st.type, cls: "border-slate-200 bg-slate-50 text-slate-600" };
}

function StepRow({ st, n, sources }: { st: TrailStep; n: number; sources: Trail["functions"] }) {
  const kind = stepKind(st);
  const src = st.function ? sources[st.function] : undefined;
  return (
    <Fold testId="trail-step" className="border-t border-slate-100 py-1.5 first:border-t-0"
      head={
        <div className="flex items-center gap-2 text-[12.5px]">
          <span className="w-5 text-right text-[11px] text-slate-400">{n}</span>
          <span className="font-medium text-slate-800">{st.name}</span>
          <span className={cn("rounded border px-1.5 py-px text-[10.5px] font-medium", kind.cls)}>{kind.label}</span>
          {st.function && <code className="text-[11px] text-violet-700">{st.function}()</code>}
          {st.status !== "ok" && <StatusBadge status={st.status} />}
          <span className="ml-auto text-[11px] text-slate-400">{st.queries.length ? `${st.queries.length} query · ` : ""}{msToHuman(st.duration_ms)}</span>
        </div>
      }>
      <div className="space-y-2">
        {st.description && <p className="text-[12px] text-slate-600">{st.description}</p>}
        {st.queries.map((q, i) => <QueryBlock key={i} q={q} />)}
        {st.function && st.args && Object.keys(st.args).length > 0 && (
          <div><div className="mb-1 text-[11px] font-medium text-slate-500">Called {st.function} with</div><Json value={st.args} /></div>
        )}
        {src?.source && <SqlBlock sql={src.source} title={`Python · ${src.module}.${src.name}`} meta={<span>registered function</span>} maxHeight={260} />}
        {st.sandbox && (
          <div className="space-y-1">
            <SqlBlock sql={st.sandbox.code} title={`Python sandbox · ${st.sandbox.purpose}`} maxHeight={260}
              meta={<span className={cn(st.sandbox.status !== "ok" && "text-red-400")}>{st.sandbox.status} · {st.sandbox.backend} · {st.sandbox.duration_ms} ms</span>} />
            {st.sandbox.error && <p className="text-[11px] text-red-700">{st.sandbox.error}</p>}
          </div>
        )}
        {st.output !== undefined && st.output !== null && (
          <div><div className="mb-1 text-[11px] font-medium text-slate-500">Output</div><Json value={st.output} /></div>
        )}
      </div>
    </Fold>
  );
}

function RunBlock({ run, sources }: { run: TrailRun; sources: Trail["functions"] }) {
  return (
    <Fold testId="trail-run" defaultOpen className="rounded-md border bg-white px-3 py-2"
      head={
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <code className="text-[12px] text-blue-700">{run.capability_id}</code>
          <span className="font-semibold text-slate-900">{run.capability_name}</span>
          {run.playbook && <span className="text-[11px] text-slate-500">playbook {run.playbook}</span>}
          <StatusBadge status={run.status} />
          <span className="ml-auto text-[11px] text-slate-500">{run.signal_count} signal{run.signal_count === 1 ? "" : "s"} · {msToHuman(run.duration_ms)}</span>
        </div>
      }>
      <div className="space-y-1.5">
        <Line label="Methodology">{run.methodology}</Line>
        <Line label="Detection criteria">{run.detection_criteria}</Line>
        {run.message && <Line label="Note">{run.message}</Line>}
        <div className="pt-1">{run.steps.map((st, i) => <StepRow key={i} st={st} n={i + 1} sources={sources} />)}</div>
      </div>
    </Fold>
  );
}

function NodeRow({ node }: { node: TrailNode }) {
  const hasMore = node.queries.length > 0 || Object.keys(node.details ?? {}).length > 0;
  const head = (
    <div className="flex items-center gap-2 text-[12.5px]">
      <Dot status={node.status} />
      <span className="font-medium text-slate-800">{node.title}</span>
      <code className="text-[10.5px] text-slate-400">{node.node}</code>
      <span className="ml-auto flex items-center gap-2 text-[11px] text-slate-400">
        {node.queries.length > 0 && <span className="inline-flex items-center gap-1"><Database className="size-3" />{node.queries.length}</span>}
        {msToHuman(node.duration_ms)}
      </span>
    </div>
  );
  return (
    <div className="py-1" data-testid="trail-node">
      {hasMore ? (
        <Fold head={head}>
          <div className="space-y-2">
            {node.queries.map((q, i) => <QueryBlock key={i} q={q} n={i + 1} />)}
            <Json value={node.details} />
          </div>
        </Fold>
      ) : <div className="pl-5">{head}</div>}
      {node.summary && <p className="mt-0.5 pl-12 text-[12px] text-slate-600">{node.summary}</p>}
    </div>
  );
}

function Highlights({ stage, trail }: { stage: TrailStage; trail: Trail }) {
  const h = stage.highlights ?? {};
  switch (stage.key) {
    case "domain":
      return (
        <div className="space-y-1">
          <Chips label="Domains" items={h.domains} />
          <Line label="Scope">{h.mode === "cross" ? "Cross-domain" : h.mode === "single" ? "Single domain" : h.mode}{h.primary ? `, led by ${h.primary}` : ""}</Line>
          <Line label="Why">{h.reason}</Line>
          <Line label="Subject">{h.subject_entity}</Line>
          <Chips label="Not used" items={h.not_used} />
        </div>
      );
    case "context":
      return (
        <div className="space-y-1">
          <Chips label="Glossary terms" items={h.terms} />
          <Chips label="Metrics" items={h.metrics} />
          <Chips label="Entities" items={h.entities} />
          {h.relationships ? <Line label="Relationships">{h.relationships} available</Line> : null}
          <Chips label="Security context" items={h.security_context} />
        </div>
      );
    case "capabilities":
      return (
        <div className="space-y-2">
          {h.note && <p className="text-[12px] text-slate-600">{h.note}</p>}
          {(h.selected ?? []).map((c: any) => (
            <div key={c.id} className="rounded-md border border-slate-200 bg-slate-50/60 px-2.5 py-1.5 text-[12px]">
              <div className="flex flex-wrap items-center gap-2">
                <code className="text-blue-700">{c.id}</code><span className="font-medium text-slate-900">{c.name}</span>
                {c.category && <Badge variant="outline">{c.category}</Badge>}
                {c.playbook && <span className="text-[11px] text-slate-500">playbook {c.playbook}</span>}
              </div>
              {c.why && <p className="mt-0.5 text-slate-600">Why: {c.why}</p>}
            </div>
          ))}
          {(h.blocked ?? []).length > 0 && (
            <div className="text-[12px] text-slate-600">
              <div className="mb-0.5 font-medium text-slate-500">Set aside</div>
              <ul className="list-disc pl-5">{h.blocked.map((b: any, i: number) => <li key={i}>{b.id ? `${b.id} ` : ""}{b.name}{b.reason ? `: ${b.reason}` : ""}</li>)}</ul>
            </div>
          )}
        </div>
      );
    case "plan":
      return (
        <div className="space-y-1">
          <Line label="Plan">{h.plan_id ? <code className="text-[11.5px]">{h.plan_id}</code> : null}{h.approved === false ? " (rejected)" : ""}</Line>
          <Line label="Budget">{h.estimated_queries != null ? `~${h.estimated_queries} queries of ${h.query_budget ?? "?"}` : null}</Line>
          <Line label="Lookback">{h.lookback_days ? `${h.lookback_days} days` : null}</Line>
          {(h.steps ?? []).length > 0 && (
            <ol className="mt-1 list-decimal space-y-0.5 pl-9 text-[12px] text-slate-700">
              {h.steps.map((s: any, i: number) => (
                <li key={i}>{s.capability_id ? <><code className="text-blue-700">{s.capability_id}</code> {s.capability} </> : (s.name ?? s.title ?? JSON.stringify(s))}
                  {s.playbook ? <span className="text-slate-500"> · {s.playbook}{s.steps ? `, ${s.steps} steps` : ""}{s.sql_steps ? `, ${s.sql_steps} SQL` : ""}</span> : null}</li>
              ))}
            </ol>
          )}
        </div>
      );
    case "execute":
      return (
        <div className="space-y-2">
          {(h.runs ?? []).map((r: TrailRun) => <RunBlock key={r.capability_id} run={r} sources={trail.functions} />)}
          {(h.sandbox ?? []).map((s: any) => (
            <SqlBlock key={s.id} sql={s.code} title={`Python sandbox · ${s.purpose}`} maxHeight={260}
              meta={<span>{s.status} · {s.backend} · {s.duration_ms} ms</span>} />
          ))}
        </div>
      );
    case "signals":
      return (
        <div className="space-y-1.5">
          {(h.signals ?? []).length === 0 && <p className="text-[12px] text-slate-500">No signal passed the detection criteria.</p>}
          {(h.signals ?? []).map((s: any, i: number) => (
            <div key={s.id ?? i} data-testid="trail-signal" className="rounded-md border border-slate-200 px-2.5 py-1.5 text-[12px]">
              <div className="flex flex-wrap items-center gap-2">
                {s.rank && <span className="text-[11px] text-slate-400">#{s.rank}</span>}
                <span className="font-medium text-slate-900">{s.title}</span>
                <ClassificationBadge value={s.classification} />
                <SeverityBadge severity={s.severity} />
                <span className="ml-auto text-[11px] text-slate-500">
                  {s.priority != null && <>priority {Math.round(s.priority)}</>}{s.confidence != null && <> · confidence {Math.round(s.confidence * 100)}%</>}
                </span>
              </div>
              <div className="mt-1 space-y-0.5">
                <Line label="Capability">{s.capability_id ? `${s.capability_id} ${s.capability_name ?? ""}` : null}</Line>
                <Line label="Detection criteria">{s.detection_criteria}</Line>
                <Line label="How it was found">{s.how_discovered}</Line>
                <Line label="Affected">{s.affected_count != null ? String(s.affected_count) : null}</Line>
              </div>
            </div>
          ))}
        </div>
      );
    case "output":
      return (
        <div className="space-y-1.5">
          {h.narrative && <div className="whitespace-pre-wrap rounded-md border border-slate-200 bg-white px-3 py-2 text-[12.5px] leading-relaxed text-slate-800">{h.narrative}</div>}
          <Chips label="Views" items={(h.views ?? []).map((v: any) => v.title || v.type)} />
          <Chips label="Follow-ups" items={h.follow_ups} />
          {(h.errors ?? []).length > 0 && <Line label="Issues">{h.errors.join("; ")}</Line>}
        </div>
      );
    default:
      return null;
  }
}

const STAGE_ICON: Partial<Record<TrailStage["key"], React.ReactNode>> = {
  execute: <Code2 className="size-3.5" />, signals: <Radar className="size-3.5" />, plan: <Workflow className="size-3.5" />,
};

function StageBlock({ stage, n, trail, last }: { stage: TrailStage; n: number; trail: Trail; last: boolean }) {
  const queries = stage.nodes.reduce((a, x) => a + x.queries.length, 0)
    + (stage.key === "execute" ? (stage.highlights?.runs ?? []).reduce((a: number, r: TrailRun) => a + r.steps.reduce((b, s) => b + s.queries.length, 0), 0) : 0);
  return (
    <li className="relative flex gap-3 pb-5" data-testid="trail-stage">
      {!last && <span className="absolute top-8 left-[13px] h-[calc(100%-1.5rem)] w-px bg-slate-200" />}
      <span className={cn("z-10 grid size-7 shrink-0 place-items-center rounded-full text-[12px] font-semibold",
        stage.status === "error" ? "bg-red-100 text-red-700" : "bg-blue-600 text-white")}>{n}</span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-[14px] font-semibold text-slate-900">{STAGE_ICON[stage.key]}{stage.title}</h3>
          {stage.status !== "ok" && <StatusBadge status={stage.status} />}
          <span className="ml-auto text-[11px] text-slate-500">{queries ? `${queries} quer${queries === 1 ? "y" : "ies"} · ` : ""}{msToHuman(stage.duration_ms)}</span>
        </div>
        <p className="text-[12px] text-slate-500">{stage.description}</p>
        <div className="mt-2 space-y-2">
          <Highlights stage={stage} trail={trail} />
          {stage.nodes.length > 0 && (
            <Fold head={<span className="text-[11.5px] font-medium text-slate-500">Agent steps ({stage.nodes.length})</span>}>
              {stage.nodes.map((nd, i) => <NodeRow key={i} node={nd} />)}
            </Fold>
          )}
        </div>
      </div>
    </li>
  );
}

export function ExecutionTrailView({ trail }: { trail: Trail }) {
  const [all, setAll] = React.useState<boolean | null>(null);
  const t = trail.totals;
  const download = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(trail, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `execution-trail-${trail.investigation_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };
  const stat = (v: number, label: string) => <span><b className="text-slate-900">{v}</b> {label}</span>;
  return (
    <OpenAll.Provider value={{ all }}>
      <div className="space-y-3" data-testid="execution-trail">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-slate-600">
          {stat(t.capabilities, t.capabilities === 1 ? "capability" : "capabilities")}
          {stat(t.queries, t.queries === 1 ? "query" : "queries")}
          {stat(t.python_steps, t.python_steps === 1 ? "Python step" : "Python steps")}
          {t.sandbox_runs > 0 && stat(t.sandbox_runs, "sandbox runs")}
          {stat(t.signals, t.signals === 1 ? "signal" : "signals")}
          <span>{msToHuman(t.duration_ms)}</span>
          <span className="ml-auto flex gap-1.5">
            <Button size="sm" variant="outline" onClick={() => setAll(true)}>Expand all</Button>
            <Button size="sm" variant="outline" onClick={() => setAll(false)}>Collapse all</Button>
            <Button size="sm" variant="outline" onClick={download}><Download /> JSON</Button>
          </span>
        </div>
        <ol>{trail.stages.map((s, i) => <StageBlock key={s.key} stage={s} n={i + 1} trail={trail} last={i === trail.stages.length - 1} />)}</ol>
        {Object.keys(trail.functions).length > 0 && (
          <p className="flex items-center gap-1.5 text-[11px] text-slate-500">
            <FileCode2 className="size-3.5" /> Python steps call registered analytic functions; their source is shown as it ran. They only see the query results above.
          </p>
        )}
      </div>
    </OpenAll.Provider>
  );
}

/** Loads and shows the trail of one investigation. */
export function ExecutionTrailPanel({ investigationId }: { investigationId?: string | null }) {
  const q = useInvestigationTrail(investigationId);
  if (!investigationId) return null;
  if (q.isLoading) return <p className="text-[12px] text-slate-500">Loading the execution trail…</p>;
  if (q.error || !q.data) return <p className="text-[12px] text-slate-500">No execution trail was recorded for this answer. Answers produced before trails were added have none.</p>;
  return <ExecutionTrailView trail={q.data} />;
}
