import { Link } from "react-router-dom";
import { AlertTriangle, BookText, CheckCircle2, ClipboardList, Microscope, Sigma, Table2, XCircle } from "lucide-react";
import type { AnalysisSummary } from "@shared/types";
import { Badge, Section } from "@shared/components/ui";
import { DataTable, SqlBlock } from "@shared/components/common";
import { formatValue } from "@shared/lib/utils";
import { CsvButton } from "./RecordsView";
import { AppLink } from "@shared/lib/apps";

const CATEGORY_LABEL: Record<string, string> = {
  retrieval: "Data retrieval", descriptive: "Descriptive / comparative analysis", diagnostic: "Diagnostic analysis", discovery: "Autonomous discovery", unsupported: "Not supported by governed knowledge",
};

/** Governed-analysis details of an answer: request type, plan, registered definitions used, metric comparisons, diagnosis, gaps. */
/** One-line summary of the governance details (request type, schema conformance). */
export function governanceCount(a: AnalysisSummary): string {
  const ok = (a.output_conformance ?? []).filter((c) => c.ok).length;
  return [CATEGORY_LABEL[a.category] ?? a.category, `${ok}/${a.output_conformance?.length ?? 0} outputs conform`].join(" · ");
}

/** How the request was governed: type, plan, business terms, metrics, Python sandbox, policy and output schemas. */
export function GovernanceDetails({ analysis: a }: { analysis: AnalysisSummary }) {
  return (
    <div className="space-y-2 text-xs text-slate-700">
      <div><b>Request type:</b> {CATEGORY_LABEL[a.category] ?? a.category}{a.subtype ? ` (${a.subtype})` : ""}, {a.complexity} complexity. {(a.reasons ?? []).join("; ")}</div>
      {a.plan_id && <div><b>Plan:</b> <AppLink className="text-blue-700 hover:underline" to={`/plans/${a.plan_id}`}>{a.plan_id}</AppLink> ({a.plan_status})</div>}
      {(a.terms ?? []).length > 0 && (
        <div className="flex flex-wrap items-center gap-1"><BookText className="size-3.5" /><b>Business terms:</b>
          {a.terms.map((t) => <Badge key={t.name} variant="outline" title={t.definition}>{t.name} v{t.version}</Badge>)}
        </div>
      )}
      {(a.metrics ?? []).length > 0 && <div><b>Registered metrics:</b> {a.metrics.map((m) => `${m.name} v${m.version}`).join(", ")}</div>}
      <div><b>Python sandbox:</b> {a.python_used ? "used (isolated, audited)" : "not used"} · <b>Policy:</b> role {a.policy?.role ?? "—"}, ≤{a.policy?.max_queries} queries, ≤{a.policy?.max_rows} rows, ad-hoc SQL {a.policy?.allow_adhoc_sql ? "allowed" : "not allowed"}</div>
      {(a.output_conformance ?? []).length > 0 && (
        <div><b>Output schemas:</b> {a.output_conformance.map((c) => `${c.schema}${c.version ? ` v${c.version}` : ""} ${c.ok ? "✓" : `✗ (${c.issues.join("; ")})`}`).filter((x, i, arr) => arr.indexOf(x) === i).join(", ")}</div>
      )}
    </div>
  );
}

export function AnalysisPanel({ analysis: a, governance = true }: { analysis?: AnalysisSummary | null; governance?: boolean }) {
  if (!a || !a.category) return null;
  const tables = (a.views ?? []).filter((v: any) => v.type === "data_table" && v.kind !== "records"); // records render with the answer (RecordsView)
  const comps = (a.views ?? []).filter((v: any) => v.type === "metric_comparison");
  const d = a.diagnosis;
  return (
    <div className="space-y-3">
      {tables.map((v: any, i: number) => (
        <div key={i} className="rounded-lg border bg-white p-3">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-[13px] font-semibold text-slate-800">
            <Table2 className="size-4 text-blue-600" /> {v.title}
            <Badge variant="outline">approved query {v.query?.key} v{v.query?.version}</Badge>
            <span className="text-xs font-normal text-slate-500">{v.row_count} row(s) · {Object.entries(v.params ?? {}).filter(([k]) => !["as_of", "since"].includes(k)).map(([k, x]) => `${k} = ${x}`).join(", ")}</span>
            <CsvButton className="ml-auto" name={v.title} columns={v.columns} rows={v.rows ?? []} />
          </div>
          <DataTable columns={(v.columns ?? []).filter((c: string) => !c.endsWith("_id"))} rows={v.rows ?? []} maxRows={50} />
          <div className="mt-2"><SqlBlock sql={v.sql} title="Approved SQL" maxHeight={160} /></div>
        </div>
      ))}
      {comps.map((v: any, i: number) => (
        <div key={i} className="rounded-lg border bg-white p-3">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-[13px] font-semibold text-slate-800">
            <Sigma className="size-4 text-blue-600" /> {v.title}
            {(v.metrics ?? []).map((m: any) => <Badge key={m.key} variant="outline">{m.name} v{m.version}</Badge>)}
            <CsvButton className="ml-auto" name={v.title} columns={["dimension", ...(v.metrics ?? []).map((m: any) => m.key)]} rows={v.rows ?? []} />
          </div>
          <DataTable
            columns={["dimension", ...(v.metrics ?? []).map((m: any) => m.key)]}
            rows={(v.rows ?? []).map((r: any) => Object.fromEntries([["dimension", r.dimension], ...(v.metrics ?? []).map((m: any) => [m.key, r[m.key] == null ? "—" : formatValue(r[m.key], m.format)])]))}
            maxRows={40}
          />
          {(v.observations ?? []).length > 0 && <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-slate-700">{v.observations.map((o: string) => <li key={o}>{o}</li>)}</ul>}
          <div className="mt-2 space-y-1 text-[11px] text-slate-500">
            {(v.metrics ?? []).map((m: any) => <div key={m.key}><b>{m.name}</b>: {m.definition}</div>)}
          </div>
        </div>
      ))}
      {d && (
        <div className="rounded-lg border bg-white p-3 text-xs">
          <div className="mb-2 flex items-center gap-2 text-[13px] font-semibold text-slate-800"><Microscope className="size-4 text-violet-600" /> Diagnosis: {d.subject}</div>
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <div className="mb-1 font-semibold text-green-800">Supported by evidence</div>
              {(d.supported_factors ?? []).map((f: any) => <div key={f.factor} className="flex gap-1.5 py-0.5"><CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-green-600" /><span><b>{f.label}</b>: {f.evidence}</span></div>)}
              {!d.supported_factors?.length && <span className="text-slate-500">None met its threshold.</span>}
            </div>
            <div>
              <div className="mb-1 font-semibold text-slate-600">Ruled out</div>
              {(d.ruled_out_factors ?? []).map((f: any) => <div key={f.factor} className="flex gap-1.5 py-0.5 text-slate-600"><XCircle className="mt-0.5 size-3.5 shrink-0 text-slate-400" /><span>{f.label}{f.evidence ? `: ${f.evidence}` : ""}</span></div>)}
            </div>
          </div>
        </div>
      )}
      {a.gap && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" />
          <span>Recorded as capability gap #{a.gap.id} for SME review{a.gap.occurrences > 1 ? ` (asked ${a.gap.occurrences} times)` : ""}. No metric or SQL was invented to answer it.</span>
        </div>
      )}
      {governance && (
        <div className="overflow-hidden rounded-lg border bg-white">
          <Section title="How this was governed" icon={<ClipboardList />} count={governanceCount(a)}>
            <GovernanceDetails analysis={a} />
          </Section>
        </div>
      )}
    </div>
  );
}
