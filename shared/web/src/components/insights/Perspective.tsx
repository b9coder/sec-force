import { CheckCircle2, Compass, Eye, ListOrdered, Search, Telescope } from "lucide-react";
import type { AnalyticsType, Insight, Prediction, Recommendation } from "@shared/types";
import { Badge, Tip } from "@shared/components/ui";
import { cn } from "@shared/lib/utils";

/** What each analytical perspective answers, shown on badges, filters and in the catalog. */
export const PERSPECTIVES: Record<AnalyticsType, { label: string; question: string; variant: "blue" | "amber" | "violet" | "green"; icon: typeof Eye }> = {
  descriptive: { label: "Descriptive", question: "What happened?", variant: "blue", icon: Eye },
  diagnostic: { label: "Diagnostic", question: "Why did it happen?", variant: "amber", icon: Search },
  predictive: { label: "Predictive", question: "What is likely to happen?", variant: "violet", icon: Telescope },
  prescriptive: { label: "Prescriptive", question: "What should we do?", variant: "green", icon: Compass },
};

export function AnalyticsTypeBadge({ type, className, secondary }: { type?: AnalyticsType | null; className?: string; secondary?: boolean }) {
  const p = PERSPECTIVES[type ?? "descriptive"] ?? PERSPECTIVES.descriptive;
  const Icon = p.icon;
  return (
    <Tip content={`${p.label} analysis: ${p.question}`}>
      <Badge variant={secondary ? "outline" : p.variant} className={className} data-testid="analytics-type">
        <Icon className="size-3" /> {p.label}
      </Badge>
    </Tip>
  );
}

const num = (v: number | null | undefined, unit?: string) => {
  if (v === null || v === undefined) return "—";
  const digits = unit === "breaches" ? 1 : Math.abs(v) >= 100 ? 0 : 1;
  return Number(v).toLocaleString(undefined, { maximumFractionDigits: digits });
};

/** A validated prediction: the estimate and its interval per entity, the horizon, the method and the backtest. */
export function PredictionBlock({ prediction }: { prediction: Prediction }) {
  const p = prediction;
  const bt = p.backtest ?? {};
  const level = Math.round((p.interval_level ?? 0.8) * 100);
  const backtest =
    bt.skill !== undefined
      ? `Backtest from ${bt.as_of}: ${bt.items} findings, predicted ${bt.predicted_breaches} breaches, actual ${bt.actual_breaches}; Brier ${bt.brier} vs ${bt.base_rate_brier} for the base rate`
      : bt.interval_coverage !== undefined && bt.groups !== undefined
        ? `Backtest ${bt.weeks} weeks back on ${bt.groups} groups: the interval held the actual value for ${Math.round(bt.interval_coverage * 100)}%`
        : bt.median_error !== undefined && bt.median_error !== null
          ? `Backtest on held-out periods: median error ${Math.round(bt.median_error * 100)}%, interval held ${Math.round((bt.interval_coverage ?? 0) * 100)}% of actual values; ${bt.validated} of ${bt.series} series validated`
          : "Backtest passed";
  return (
    <div data-testid="prediction" className="mt-3 rounded-md border border-violet-200 bg-violet-50/50 px-3 py-2.5 text-[12.5px] text-slate-700">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="flex items-center gap-1 font-medium text-violet-900">
          <Telescope className="size-3.5" /> {p.estimate_label ?? "Prediction"}
        </span>
        <span>Horizon: {p.horizon}{p.target_date ? ` (to ${p.target_date})` : ""}</span>
        <span>{level}% interval</span>
        <span className="flex items-center gap-1 text-emerald-700">
          <CheckCircle2 className="size-3.5" /> Validated by backtest
        </span>
      </div>
      {p.items?.length > 0 && (
        <table className="mt-2 w-full text-left text-[12px]">
          <thead className="text-[11px] text-muted-foreground">
            <tr>
              <th className="py-0.5 font-medium">Entity</th>
              <th className="py-0.5 text-right font-medium">Now</th>
              <th className="py-0.5 text-right font-medium">Estimate</th>
              <th className="py-0.5 text-right font-medium">{level}% interval</th>
            </tr>
          </thead>
          <tbody>
            {p.items.map((it, k) => (
              <tr key={it.id ?? k} className="border-t border-violet-100">
                <td className="py-1 pr-2">{it.name ?? it.id}</td>
                <td className="py-1 text-right tabular-nums">{num(it.current)}</td>
                <td className="py-1 text-right font-semibold tabular-nums text-slate-900">{num(it.estimate, it.unit)}</td>
                <td className="py-1 text-right tabular-nums">
                  {num(it.low, it.unit)} – {num(it.high, it.unit)} {it.unit ? <span className="text-muted-foreground">{it.unit}</span> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="mt-2 text-[11.5px] text-slate-600">
        <span className="font-medium">Method:</span> {p.method ?? p.methods?.join(" or ")}. {backtest}.
      </p>
      <p className="mt-0.5 text-[11.5px] text-slate-600">
        <span className="font-medium">Uncertainty:</span> {p.uncertainty}
      </p>
      {p.not_validated && p.not_validated.length > 0 && (
        <p className="mt-0.5 text-[11.5px] text-slate-500">
          Not forecast (backtest failed): {p.not_validated.slice(0, 4).join("; ")}
          {p.not_validated.length > 4 ? ` and ${p.not_validated.length - 4} more` : ""}.
        </p>
      )}
    </div>
  );
}

/** Ranked recommendations: each action with why, its evidence and its constraints. */
export function RecommendationBlock({ recommendation }: { recommendation: Recommendation }) {
  const r = recommendation;
  return (
    <div data-testid="recommendation" className="mt-3 rounded-md border border-emerald-200 bg-emerald-50/50 px-3 py-2.5 text-[12.5px] text-slate-700">
      <div className="flex items-center gap-1 font-medium text-emerald-900">
        <ListOrdered className="size-3.5" /> Recommended actions, in order
      </div>
      <ol className="mt-1.5 space-y-1.5">
        {r.actions.map((a) => (
          <li key={`${a.rank}-${a.target}`} className="flex gap-2">
            <span className="mt-px flex size-4.5 shrink-0 items-center justify-center rounded-full bg-emerald-600 text-[10px] font-semibold text-white">{a.rank}</span>
            <div className="min-w-0">
              <div className="font-medium text-slate-900">{a.action}</div>
              {a.why && (
                <div className="text-[11.5px]">
                  <span className="text-muted-foreground">Why: </span>
                  {a.why}
                </div>
              )}
              {a.constraints && (
                <div className="text-[11.5px] text-amber-800">
                  <span className="text-amber-700/80">Constraint: </span>
                  {a.constraints}
                </div>
              )}
              {a.impact && <div className="text-[11.5px] text-emerald-800">Impact: {a.impact}</div>}
              {Object.keys(a.evidence ?? {}).length > 0 && (
                <div className="mt-0.5 flex flex-wrap gap-1">
                  {Object.entries(a.evidence).map(([k, v]) => (
                    <span key={k} className="rounded border bg-white px-1 py-px text-[10.5px] text-slate-600">
                      {k.replace(/_/g, " ")}: {typeof v === "number" ? Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(v)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </li>
        ))}
      </ol>
      {r.expected_impact && <p className="mt-2 text-[11.5px] font-medium text-emerald-900">{r.expected_impact}</p>}
      <p className="mt-1 text-[11.5px] text-slate-600">
        <span className="font-medium">Basis:</span> {r.basis}
      </p>
      {r.constraints?.length > 0 && (
        <ul className="mt-0.5 list-disc pl-4 text-[11.5px] text-slate-600">
          {r.constraints.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The perspective-specific part of a signal card: a prediction or a recommendation, when the signal has one. */
export function PerspectiveDetail({ insight, className }: { insight: Insight; className?: string }) {
  if (!insight.prediction && !insight.recommendation) return null;
  return (
    <div className={cn(className)}>
      {insight.prediction && <PredictionBlock prediction={insight.prediction} />}
      {insight.recommendation && <RecommendationBlock recommendation={insight.recommendation} />}
    </div>
  );
}
