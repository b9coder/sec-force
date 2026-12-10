import * as React from "react";
import { Link } from "react-router-dom";
import {
  BarChart3, BookOpen, Search, CornerLeftUp, ChevronDown, Brain, Database, FlaskConical, GitBranch, Lightbulb, ListChecks, MessageSquare, Network, Route, Sigma, Table2, Target, ThumbsDown, ThumbsUp, TrendingDown, TrendingUp, TriangleAlert, Users, Workflow,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@shared/services/api";
import type { Insight } from "@shared/types";
import { Badge, Button, Section, Textarea, Tip } from "@shared/components/ui";
import { ClassificationBadge, ConfidenceMeter, DataTable, DomainBadge, KeyValue, SeverityBadge, SqlBlock, StatusBadge } from "@shared/components/common";
import { TrendChart } from "@shared/components/charts";
import { cn, formatValue } from "@shared/lib/utils";
import { AppLink } from "@shared/lib/apps";
import { AnalyticsTypeBadge, PerspectiveDetail } from "./Perspective";
import { ThreatIntelDetail } from "./ThreatIntel";
import { ProposedActions } from "./Actions";

const SCORE_LABELS: Record<string, string> = {
  business_impact: "Business impact",
  security_severity: "Security severity",
  trend_deterioration: "Trend deterioration",
  statistical_deviation: "Statistical deviation",
  persistence: "Persistence",
  confidence: "Confidence",
  data_completeness: "Data completeness",
};

const RATINGS = [
  { key: "useful", label: "Useful", icon: ThumbsUp },
  { key: "not_useful", label: "Not useful", icon: ThumbsDown },
  { key: "incorrect", label: "Incorrect", icon: TriangleAlert },
  { key: "needs_investigation", label: "Needs investigation", icon: FlaskConical },
] as const;

/** The card's footer: the evidence toggle on the left, icon-only feedback on the right (labels on hover). */
function Footer({ insight, left }: { insight: Insight; left: React.ReactNode }) {
  const [rating, setRating] = React.useState<string | null>(insight.feedback?.[0]?.rating ?? null);
  const [comment, setComment] = React.useState("");
  const [open, setOpen] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const submit = async (r: string, c = "") => {
    setBusy(true);
    try {
      await api.post(`/api/insights/${insight.id}/feedback`, { rating: r, comment: c });
      setRating(r);
      setOpen(false);
      setComment("");
      toast.success("Feedback recorded. It is used to tune signal scoring.");
    } catch (e: any) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="border-t bg-slate-50/60 px-4 py-1.5">
      <div className="flex items-center gap-2">
        {left}
        {insight.id && (
          <div className="ml-auto flex items-center gap-0.5" role="group" aria-label="Was this signal helpful?">
            {RATINGS.map((r) => (
              <Tip key={r.key} content={r.label}>
                <Button
                  size="icon-sm"
                  variant={rating === r.key ? "default" : "ghost"}
                  aria-label={r.label}
                  aria-pressed={rating === r.key}
                  className={rating === r.key ? "" : "text-slate-500 hover:text-slate-900"}
                  disabled={busy}
                  onClick={() => (r.key === "useful" ? submit(r.key) : (setOpen(true), setRating(r.key)))}
                >
                  <r.icon />
                </Button>
              </Tip>
            ))}
          </div>
        )}
      </div>
      {open && rating && (
        <div className="mt-2 flex gap-2">
          <Textarea rows={2} placeholder="Optional: what was wrong or what should be checked?" value={comment} onChange={(e) => setComment(e.target.value)} />
          <Button size="sm" disabled={busy} onClick={() => submit(rating, comment)}>
            Submit
          </Button>
        </div>
      )}
    </div>
  );
}

function plural(n: number | undefined | null, one: string, many: string): string | null {
  return n ? `${n} ${n === 1 ? one : many}` : null;
}

export function TrendPill({ insight }: { insight: Insight }) {
  const t = insight.trend;
  if (!t || t.deterioration_pct === undefined || t.deterioration_pct === null) return null;
  const worse = t.deterioration_pct > 0;
  const Icon = (t.change_pct ?? 0) >= 0 ? TrendingUp : TrendingDown;
  return (
    <span className={cn("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium", worse ? "bg-red-50 text-red-700" : "bg-green-50 text-green-700")}>
      <Icon className="size-3" />
      {formatValue(t.change_pct ?? t.deterioration_pct, "pct_change")} vs baseline
    </span>
  );
}

/** The affected entities at a glance: how many, and the first few by name. */
export function EntityPreview({ insight }: { insight: Insight }) {
  const ents = insight.affected_entities ?? [];
  const n = insight.affected_count ?? ents.length;
  if (!n) return null;
  const kind = (insight.entity_key ?? insight.entity_type ?? ents[0]?.type ?? "entity").split(".").pop()!.replace(/_/g, " ");
  const shown = ents.slice(0, 4).map((e) => e.name).filter(Boolean);
  return (
    <div data-testid="entity-preview" className="mt-2 flex flex-wrap items-center gap-1 text-[11.5px] text-slate-600">
      <Users className="size-3.5 text-slate-400" />
      <span className="font-medium text-slate-700">
        {n} {n === 1 ? kind : kind.endsWith("s") ? kind : `${kind}s`}
      </span>
      {shown.map((nm) => (
        <span key={nm} className="rounded border bg-slate-50 px-1.5 py-px text-slate-600">
          {nm}
        </span>
      ))}
      {n > shown.length && <span className="text-slate-400">+{n - shown.length} more</span>}
    </div>
  );
}

/** One line on what the finding rests on: the detection, the window, the evidence rows and the queries. */
function EvidenceSummary({ insight }: { insight: Insight }) {
  const i = insight;
  const parts = [
    i.capability_id ? `Detected by ${i.capability_id}` : i.capability_name ? i.capability_name : null,
    i.time_period?.start ? `${i.time_period.start} → ${i.time_period.end}` : i.time_period?.lookback_days ? `last ${i.time_period.lookback_days} days` : null,
    plural(i.evidence?.row_count, "evidence row", "evidence rows"),
    plural(i.sql?.length, "governed query", "governed queries"),
    (i.data_sources ?? []).length ? (i.data_sources ?? []).join(", ") : null,
  ].filter(Boolean);
  if (!parts.length) return null;
  return <p data-testid="evidence-summary" className="mt-1.5 text-[11px] text-muted-foreground">Evidence: {parts.join(" · ")}</p>;
}

export function InsightCard({
  insight,
  defaultExpanded = false,
  index,
  onInvestigate,
}: {
  insight: Insight;
  defaultExpanded?: boolean;
  index?: number;
  /** starts (or continues) the evidence-backed investigation of this signal */
  onInvestigate?: (insight: Insight) => void;
}) {
  const i = insight;
  const ev = i.evidence ?? { columns: [], rows: [], row_count: 0, calculations: [] };
  const [details, setDetails] = React.useState(false);
  const detailCount = [
    plural(i.affected_count ?? i.affected_entities?.length, "entity", "entities"),
    plural(ev.row_count, "evidence row", "evidence rows"),
    plural(i.sql?.length, "query", "queries"),
    plural(i.hypotheses?.length, "hypothesis", "hypotheses"),
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className={cn("overflow-hidden rounded-lg border bg-white shadow-[var(--shadow-card)]", i.classification === "hypothesis" && "border-violet-200")}>
      <div className="px-4 pt-3.5 pb-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {index !== undefined && <span className="mr-0.5 text-xs font-semibold text-slate-400">#{index + 1}</span>}
          <SeverityBadge severity={i.severity} />
          <ClassificationBadge value={i.classification} />
          <AnalyticsTypeBadge type={i.analytics_type} />
          {i.complementary && (
            <Tip content="Not what you asked, but a material, evidence-backed outcome from another analytical perspective">
              <Badge variant="outline">Also worth knowing</Badge>
            </Tip>
          )}
          <DomainBadge domain={i.domain} />
          {i.cross_domain && (
            <Badge variant="violet">
              <Network className="size-3" /> Cross-domain
            </Badge>
          )}
          <TrendPill insight={i} />
          <span className="ml-auto flex items-center gap-3">
            <span className="text-[11px] text-muted-foreground">Priority {Math.round(i.priority)}</span>
            <ConfidenceMeter value={i.confidence} label={i.confidence_label} compact />
          </span>
        </div>
        <h3 className="mt-2 text-[14.5px] font-semibold leading-snug text-slate-900">{i.title}</h3>
        {i.parent_signal && (
          <p className="mt-0.5 flex items-center gap-1 text-[11px] text-slate-500">
            <CornerLeftUp className="size-3" /> Found while investigating “{i.parent_signal.title}”
          </p>
        )}
        <p className="mt-1 text-[13px] leading-relaxed text-slate-600">{i.summary}</p>
        <EntityPreview insight={i} />
        <EvidenceSummary insight={i} />
        {i.metrics?.length > 0 && (
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            {i.metrics.slice(0, 4).map((m) => (
              <div key={m.label} className="rounded-md border bg-slate-50/70 px-2.5 py-2">
                <div className="truncate text-[11px] text-muted-foreground">{m.label}</div>
                <div className="text-[15px] font-semibold tabular-nums text-slate-900">{formatValue(m.value, m.format)}</div>
                {m.baseline !== undefined && m.baseline !== null && (
                  <div className="text-[10.5px] text-muted-foreground">
                    {m.baseline_label ?? "baseline"} {formatValue(m.baseline, m.format)}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
        <PerspectiveDetail insight={i} />
        <ThreatIntelDetail insight={i} />
        {i.recommended_action && !i.recommendation && (
          <div className="mt-3 flex gap-2 rounded-md border border-blue-100 bg-blue-50/60 px-3 py-2 text-[13px] text-blue-900">
            <Target className="mt-0.5 size-4 shrink-0 text-blue-600" />
            <div>
              <span className="font-medium">Recommended action: </span>
              {i.recommended_action}
            </div>
          </div>
        )}
        <ProposedActions insight={i} />
      </div>

      <div className="border-t">
        {i.trend?.points?.length ? (
          <Section title={`Trend: ${i.trend.label ?? "over time"}`} icon={<BarChart3 />} defaultOpen={defaultExpanded}>
            <TrendChart trend={i.trend} />
            {i.baseline_comparison && <p className="mt-1 text-xs text-muted-foreground">{i.baseline_comparison}</p>}
          </Section>
        ) : null}
        {/* The detail sections stay hidden until the analyst opens them from the footer's "Evidence and details" link. */}
        {details && (
        <div data-testid="insight-details" className="my-1 ml-5 mr-4 border-l pl-2">
        <Section title="Affected entities" icon={<Users />} count={i.affected_count ?? i.affected_entities?.length}>
          {i.affected_entities?.length ? (
            <DataTable
              columns={["name", "id", ...Object.keys(i.affected_entities[0].metrics ?? {}).slice(0, 6)]}
              rows={i.affected_entities.map((e) => ({ name: e.name, id: e.id, ...(e.metrics ?? {}) }))}
              maxRows={25}
            />
          ) : (
            <p className="text-xs text-muted-foreground">No specific entities: this is an aggregate signal.</p>
          )}
        </Section>
        <Section title="Supporting evidence" icon={<Table2 />} count={ev.row_count}>
          <DataTable columns={ev.columns} rows={ev.rows} maxRows={25} />
          {ev.population !== undefined && <p className="mt-1.5 text-[11px] text-muted-foreground">Population evaluated: {ev.population}</p>}
          {ev.calculations?.length > 0 && (
            <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-slate-600">
              {ev.calculations.map((c, k) => (
                <li key={k}>{c}</li>
              ))}
            </ul>
          )}
        </Section>
        <Section title="Methodology & detection criteria" icon={<Sigma />}>
          <KeyValue
            items={[
              ["Capability", i.capability_id ? <AppLink className="text-blue-700 hover:underline" to={`/admin/catalog/${i.capability_id}`}>{i.capability_id} · {i.capability_name}</AppLink> : i.capability_name],
              ["Methodology", i.methodology],
              ["Detection criteria", i.detection_criteria ? <code className="text-xs">{i.detection_criteria}</code> : "—"],
              ["Time period", i.time_period ? `${i.time_period.start} → ${i.time_period.end} (${i.time_period.lookback_days} days)` : "—"],
            ]}
          />
        </Section>
        <Section title="Scoring breakdown" icon={<ListChecks />}>
          <div className="space-y-1.5">
            {Object.entries(i.scores ?? {}).map(([k, v]) => (
              <div key={k} className="flex items-center gap-3 text-xs">
                <span className="w-44 text-slate-600">{SCORE_LABELS[k] ?? k}</span>
                <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                  <div className="h-full rounded-full bg-blue-600" style={{ width: `${Math.round(Number(v) * 100)}%` }} />
                </div>
                <span className="w-10 text-right tabular-nums text-slate-700">{Math.round(Number(v) * 100)}</span>
              </div>
            ))}
            <p className="pt-1 text-[11px] text-muted-foreground">Severity reflects the potential impact. Confidence reflects how strong the evidence is. They are scored separately.</p>
          </div>
        </Section>
        <Section title="Ontology relationships used" icon={<GitBranch />} count={i.relationships?.length}>
          {i.relationships?.length ? (
            <div className="space-y-1">
              {i.relationships.map((r) => (
                <div key={r.key} className="flex items-center gap-2 text-xs">
                  <code className="rounded bg-slate-100 px-1.5 py-0.5">{r.source}</code>
                  <span className="font-medium text-blue-700">{r.name}</span>
                  <code className="rounded bg-slate-100 px-1.5 py-0.5">{r.target}</code>
                  {r.rows_resolved !== undefined && <span className="text-muted-foreground">({r.rows_resolved} rows)</span>}
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">None recorded.</p>
          )}
        </Section>
        <Section title="SQL executed" icon={<Database />} count={i.sql?.length}>
          <div className="space-y-2">
            {(i.sql ?? []).map((q, k) => (
              <SqlBlock key={k} sql={q.sql} title={q.purpose} meta={<span>{q.rows ?? 0} rows · {q.duration_ms ?? 0} ms</span>} />
            ))}
          </div>
        </Section>
        {i.playbook && (
          <Section title={`Playbook: ${i.playbook.name}`} icon={<Workflow />} count={i.playbook.steps?.length}>
            <ol className="space-y-1 text-xs">
              {i.playbook.steps.map((s, k) => (
                <li key={k} className="flex items-center gap-2">
                  <span className="w-5 text-right text-slate-400">{k + 1}.</span>
                  <Badge variant="outline">{s.type}</Badge>
                  <span className="flex-1 text-slate-700">{s.name}</span>
                  <StatusBadge status={s.status} />
                </li>
              ))}
            </ol>
          </Section>
        )}
        <Section title="Data sources & how it was discovered" icon={<Route />}>
          <KeyValue
            items={[
              ["Data sources", (i.data_sources ?? []).join(", ") || "—"],
              ["How discovered", i.how_discovered],
              ["Related domains", (i.related_domains ?? []).join(", ") || "—"],
              ["Investigation", i.investigation_id ? <AppLink className="text-blue-700 hover:underline" to={`/investigations/${i.investigation_id}`}>{i.investigation_id}</AppLink> : "—"],
            ]}
          />
        </Section>
        {i.hypotheses?.length > 0 && (
          <Section title="Possible explanations (hypotheses)" icon={<Lightbulb />} count={i.hypotheses.length}>
            <ul className="list-disc space-y-1 pl-5 text-[13px] text-slate-700">
              {i.hypotheses.map((h, k) => (
                <li key={k}>{h}</li>
              ))}
            </ul>
            <p className="mt-1.5 text-[11px] text-muted-foreground">Hypotheses are not confirmed by data. Validate them before acting.</p>
          </Section>
        )}
        </div>
        )}
      </div>
      <Footer
        insight={i}
        left={
          <>
          {onInvestigate && i.id && (
            <Button size="sm" variant="outline" className="mr-2 h-6 text-[11.5px]" onClick={() => onInvestigate(i)}>
              <Search className="size-3.5" /> Investigate
            </Button>
          )}
          <button
            type="button"
            aria-expanded={details}
            onClick={() => setDetails((d) => !d)}
            className="inline-flex min-w-0 items-center gap-1 text-[11.5px] text-slate-500 hover:text-slate-900"
          >
            <BookOpen className="size-3.5 shrink-0" />
            <span className="font-medium">Evidence and details</span>
            {detailCount && <span className="truncate text-slate-400">({detailCount})</span>}
            <ChevronDown className={cn("size-3.5 shrink-0 transition-transform", !details && "-rotate-90")} />
          </button>
          </>
        }
      />
    </div>
  );
}

export function InsightList({ insights, expandFirst, onInvestigate }: { insights: Insight[]; expandFirst?: boolean; onInvestigate?: (insight: Insight) => void }) {
  return (
    <div className="space-y-3">
      {insights.map((x, k) => (
        <InsightCard key={x.id ?? k} insight={x} index={k} defaultExpanded={expandFirst && k === 0} onInvestigate={onInvestigate} />
      ))}
    </div>
  );
}

export const InsightIcons = { Brain, BookOpen, MessageSquare };
