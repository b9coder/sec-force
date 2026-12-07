import { Link } from "react-router-dom";
import type { AnalyticsType, Capability } from "@shared/types";
import { Card, CardContent, CardHeader, CardTitle } from "@shared/components/ui";
import { KeyValue, TagList } from "@shared/components/common";
import { AnalyticsTypeBadge, PERSPECTIVES } from "@shared/components/insights/Perspective";

const list = (xs?: string[]) =>
  xs?.length ? <ul className="list-disc space-y-0.5 pl-4 text-xs">{xs.map((x) => <li key={x}>{x}</li>)}</ul> : <span className="text-xs text-muted-foreground">—</span>;

/** What a predictive or prescriptive capability must prove before its output is shown. */
const TRUST: Record<AnalyticsType, string> = {
  descriptive: "Measures an outcome against peers or a baseline. Findings are confirmed against the entity's own history where one exists.",
  diagnostic: "Isolates a driver of an outcome. Factors are reported as supported only when they meet their stated threshold; other ideas stay hypotheses.",
  predictive: "Reported only when the method passed a backtest on held-out history. Every prediction carries its horizon, an interval and the backtest; a failed backtest produces no prediction.",
  prescriptive: "Ranks actions with a transparent score. Every recommendation states why, the evidence and the constraints. No language-model output becomes a recommendation.",
};

/** The analytical perspective of a capability and what it needs, does and produces. */
export function PerspectiveCards({ capability: c }: { capability: Capability }) {
  const type = c.analytics_type ?? "descriptive";
  const persp = c.analytics_perspectives?.length ? c.analytics_perspectives : [type];
  const h = c.history_requirements ?? {};
  const out = c.expected_output ?? {};
  return (
    <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3" data-testid="perspective-cards">
      <Card>
        <CardHeader><CardTitle>Analytical perspective</CardTitle></CardHeader>
        <CardContent>
          <KeyValue items={[
            ["Primary", <span className="flex items-center gap-2"><AnalyticsTypeBadge type={type} /><span className="text-xs text-muted-foreground">{PERSPECTIVES[type].question}</span></span>],
            ["Also supports", persp.length > 1 ? <div className="flex flex-wrap gap-1">{persp.filter((t) => t !== type).map((t) => <AnalyticsTypeBadge key={t} type={t} secondary />)}</div> : "—"],
            ["Business questions", list(c.business_questions)],
            ["Trust rule", <span className="text-xs text-slate-600">{TRUST[type]}</span>],
          ]} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Requirements</CardTitle></CardHeader>
        <CardContent>
          <KeyValue items={[
            ["Entities", <TagList items={c.required_entities} variant="outline" />],
            ["Relationships", <TagList items={c.required_relationships} variant="outline" />],
            ["Metrics", <TagList items={c.required_metrics} variant="outline" />],
            ["History", h.min_history_days !== undefined
              ? <span className="text-xs">{h.min_history_days ? `${h.min_history_days} days` : "none (current state)"}{h.granularity ? `, ${h.granularity}` : ""}{h.windows?.length ? `; windows ${h.windows.map((w) => `${w}d`).join(", ")}` : ""}{h.note ? <span className="block text-muted-foreground">{h.note}</span> : null}</span>
              : <span className="text-xs">{c.time_windows?.map((t) => `${t}d`).join(", ") || "—"}</span>],
            ["Evidence", list(c.evidence_requirements)],
          ]} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Method &amp; criteria</CardTitle></CardHeader>
        <CardContent>
          <KeyValue items={[
            ["Methodology", <span className="text-xs">{c.methodology}</span>],
            [type === "predictive" ? "Prediction criteria" : type === "prescriptive" ? "Recommendation criteria" : "Detection criteria", <span className="text-xs">{c.detection_criteria}</span>],
            ["Validation", list(c.validation_criteria)],
          ]} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Outputs &amp; evidence</CardTitle></CardHeader>
        <CardContent>
          <KeyValue items={[
            ["Entity", out.entity ?? c.parameters?.entity ?? "—"],
            ["Outputs", list(out.outputs)],
            ["Recommended actions", list(c.recommended_actions)],
          ]} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Limitations &amp; confidence</CardTitle></CardHeader>
        <CardContent>
          <KeyValue items={[
            ["Limitations", list(c.limitations)],
            ["Confidence requires", list(c.confidence_requirements)],
          ]} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Follow-ups</CardTitle></CardHeader>
        <CardContent>
          {c.follow_ups?.length ? (
            <div className="flex flex-wrap gap-1.5">
              {c.follow_ups.map((f) => (
                <Link key={f} to={`/admin/catalog/${f}`} className="rounded-md border px-2 py-0.5 font-mono text-xs text-blue-700 hover:bg-blue-50">{f}</Link>
              ))}
            </div>
          ) : <span className="text-xs text-muted-foreground">—</span>}
          <p className="mt-2 text-[11.5px] text-muted-foreground">The agent may run a follow-up from another perspective alongside this capability, and shows its outcome only when it is material.</p>
        </CardContent>
      </Card>
    </div>
  );
}
