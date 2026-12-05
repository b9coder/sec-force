/* Security Context in answers: which SME-managed definitions the agent used (name and version), how each was applied,
   the classifications they produced for a record, and the data that was missing. */
import { AlertTriangle, BookMarked, CheckCircle2, CircleDashed, CircleHelp, CircleSlash, Info, Sparkles, TrendingUp, XCircle } from "lucide-react";
import type { ContextAdjustment, RowContext, SecurityContextBlock, SecurityContextUse } from "@shared/types";
import { Badge, Section, Tip } from "@shared/components/ui";
import { cn } from "@shared/lib/utils";

const CATEGORY_ORDER = ["security_definition", "classification_criteria", "risk_prioritization", "interpretation_guidance", "policy_exception"];
const STATUS: Record<SecurityContextUse["status"], { label: string; icon: React.ReactNode; cls: string }> = {
  applied: { label: "applied", icon: <CheckCircle2 className="size-3" />, cls: "bg-green-50 text-green-800 border-green-200" },
  partially_applied: { label: "partly applied", icon: <CircleDashed className="size-3" />, cls: "bg-amber-50 text-amber-900 border-amber-200" },
  not_evaluable: { label: "not evaluable", icon: <CircleSlash className="size-3" />, cls: "bg-slate-50 text-slate-600 border-slate-200" },
  referenced: { label: "considered", icon: <Info className="size-3" />, cls: "bg-slate-50 text-slate-600 border-slate-200" },
};

/** Classification chips for one application (Critical Application: yes / no / not determined), with why on hover. */
export function ContextChips({ context, adjustments, className }: { context?: RowContext; adjustments?: ContextAdjustment[]; className?: string }) {
  if (!context && !adjustments?.length) return null;
  const cls = context?.classifications ?? [];
  return (
    <div className={cn("flex flex-wrap items-center gap-1", className)}>
      {cls.map((c) => {
        const icon = c.value === "yes" ? <CheckCircle2 className="size-3" /> : c.value === "no" ? <XCircle className="size-3" /> : <CircleHelp className="size-3" />;
        const tone = c.value === "yes" ? "border-violet-200 bg-violet-50 text-violet-800" : c.value === "no" ? "border-slate-200 bg-white text-slate-500" : "border-amber-200 bg-amber-50 text-amber-900";
        const why = c.value === "yes" ? `Because: ${c.basis.join("; ")}` : c.value === "no" ? "Does not meet the approved criteria" : "The data cannot decide this";
        return (
          <Tip key={c.label} content={`${c.term}: ${c.value}. ${why}.${c.partial ? " Some criteria could not be checked (missing data)." : ""} Source: ${c.source}`}>
            <span className={cn("inline-flex cursor-help items-center gap-0.5 rounded border px-1.5 py-px text-[10.5px]", tone)} data-testid="context-chip">
              {icon} {c.term}{c.partial && c.value !== "yes" ? "*" : ""}
            </span>
          </Tip>
        );
      })}
      {(adjustments ?? []).map((a) => (
        <Tip key={a.key} content={`${a.text}. The score includes these points; technical severity is unchanged.`}>
          <span className="inline-flex cursor-help items-center gap-0.5 rounded border border-blue-200 bg-blue-50 px-1.5 py-px text-[10.5px] text-blue-800">
            <TrendingUp className="size-3" /> +{a.points} priority
          </span>
        </Tip>
      ))}
      {(context?.potential_priority ?? []).map((p) => (
        <Tip key={p.key} content={p.text}>
          <span className="inline-flex cursor-help items-center gap-0.5 rounded border border-dashed border-amber-300 px-1.5 py-px text-[10.5px] text-amber-900">
            <CircleDashed className="size-3" /> potential priority
          </span>
        </Tip>
      ))}
      {(context?.signals ?? []).map((s) => (
        <Tip key={s.key} content={`${s.text}. ${s.guidance}`}>
          <span className="inline-flex cursor-help items-center gap-0.5 rounded border border-dashed border-violet-300 px-1.5 py-px text-[10.5px] text-violet-800">
            <Sparkles className="size-3" /> {s.name.toLowerCase()}
          </span>
        </Tip>
      ))}
    </div>
  );
}

function UseRow({ u }: { u: SecurityContextUse }) {
  const st = STATUS[u.status] ?? STATUS.referenced;
  return (
    <div className="rounded-md border bg-white p-2" data-testid="context-use">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[12.5px] font-semibold text-slate-800">{u.name}</span>
        <Badge variant="outline">v{u.version}</Badge>
        <span className={cn("inline-flex items-center gap-0.5 rounded border px-1.5 py-px text-[10.5px]", st.cls)}>{st.icon} {st.label}</span>
        {u.sample && <Badge variant="amber">sample</Badge>}
        {u.domain && <span className="text-[10.5px] text-slate-400">{u.domain}</span>}
      </div>
      <p className="mt-0.5 text-[11.5px] leading-snug text-slate-600">{u.definition}</p>
      {u.conditions_text && <p className="mt-0.5 font-mono text-[10.5px] text-slate-500">{u.conditions_text}</p>}
      {u.notes.length > 0 && (
        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11.5px] text-slate-700">
          {u.notes.map((n) => <li key={n}>{n}</li>)}
        </ul>
      )}
      {u.why_selected.length > 0 && <p className="mt-1 text-[10.5px] text-slate-400">Selected because {u.why_selected.join("; ")}.</p>}
    </div>
  );
}

/** Every security context definition an answer used or considered, grouped by category, with facts, signals and gaps. */
export function SecurityContextPanel({ block, defaultOpen = false }: { block?: SecurityContextBlock | null; defaultOpen?: boolean }) {
  if (!block || !block.items?.length) return null;
  const applied = block.items.filter((i) => i.status === "applied" || i.status === "partially_applied").length;
  const groups = CATEGORY_ORDER.map((c) => ({ c, items: block.items.filter((i) => i.category === c) })).filter((g) => g.items.length);
  return (
    <div className="overflow-hidden rounded-lg border bg-white px-3" data-testid="security-context-panel">
      <Section title="Security context used" icon={<BookMarked />} count={`${applied} applied · ${block.items.length} selected`} defaultOpen={defaultOpen}>
        <div className="space-y-3 text-xs">
          <p className="text-slate-600">
            Published definitions from Security Context Management that apply to this question. Classifications and priority rules were evaluated on the data;
            guidance marks <i>potential</i> signals, not confirmed findings.
          </p>
          {(block.facts.length > 0 || block.signals.length > 0) && (
            <div className="space-y-1">
              {block.facts.map((f) => (
                <div key={f.text} className="flex gap-1.5"><CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-green-600" /><span><b>Fact:</b> {f.text} <span className="text-slate-400">({f.source})</span></span></div>
              ))}
              {block.signals.map((s) => (
                <div key={s.text} className="flex gap-1.5"><Sparkles className="mt-0.5 size-3.5 shrink-0 text-violet-600" /><span>{s.text} <span className="text-slate-400">({s.source})</span></span></div>
              ))}
            </div>
          )}
          {block.missing_data.length > 0 && (
            <div className="rounded-md border border-amber-200 bg-amber-50 p-2 text-amber-900">
              <div className="mb-0.5 flex items-center gap-1 font-semibold"><AlertTriangle className="size-3.5" /> Missing data (not assumed)</div>
              <ul className="list-disc space-y-0.5 pl-4">
                {block.missing_data.map((m) => <li key={m.what}>{m.what} <span className="text-amber-700">— needed by {m.needed_by.join(", ")}</span></li>)}
              </ul>
            </div>
          )}
          {groups.map((g) => (
            <div key={g.c}>
              <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{g.items[0].category_label}</div>
              <div className="grid gap-1.5 md:grid-cols-2">{g.items.map((u) => <UseRow key={u.key} u={u} />)}</div>
            </div>
          ))}
          {!!block.samples_in_use && (
            <p className="text-[11px] italic text-slate-500">{block.samples_in_use} of these definitions are sample content, published in this environment for illustration; they are not enterprise policy.</p>
          )}
        </div>
      </Section>
    </div>
  );
}
