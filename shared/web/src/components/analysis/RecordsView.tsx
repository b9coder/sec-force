import * as React from "react";
import { Database, Download, Filter, Loader2, Search, Table2 } from "lucide-react";
import { Badge, Button, Input, Section } from "@shared/components/ui";
import { DataTable, SqlBlock } from "@shared/components/common";
import { downloadRecords, downloadRows } from "@shared/lib/csv";

/** Columns shown first in the preview; every column is in the CSV. */
const LEAD = ["vulnerability_id", "incident_id", "alert_id", "vendor_id", "finding_id", "cve_id", "title", "name", "hostname", "severity", "criticality", "status", "cvss_score",
  "application_name", "server_hostname", "component", "category", "detected_at", "occurred_at", "sla_due_at", "remediated_at"];

/**
 * The records a data request asked for ("show me the vulns on pro-db-0077"): count, scope, what stands out,
 * a searchable preview, and a governed CSV download of the full result.
 */
export function RecordsView({ view: v, investigationId, index }: { view: any; investigationId?: string | null; index: number }) {
  const [q, setQ] = React.useState("");
  const [state, setState] = React.useState<{ busy?: boolean; error?: string; done?: string }>({});
  const columns: string[] = v.columns ?? [];
  const ordered = [...LEAD.filter((c) => columns.includes(c)), ...columns.filter((c) => !LEAD.includes(c))];
  const preview = ordered.filter((c) => !(c.endsWith("_id") && ordered.includes(c.replace(/_id$/, "_name")) && c !== `${v.entity}_id`)).slice(0, 12);
  const rows: Record<string, any>[] = v.rows ?? [];
  const shown = q.trim() ? rows.filter((r) => Object.values(r).some((x) => x != null && String(x).toLowerCase().includes(q.trim().toLowerCase()))) : rows;
  const breakdowns: { column: string; items: { value: string; count: number }[] }[] = v.profile?.breakdowns ?? [];
  const filters = Object.entries(v.filters ?? {}) as [string, string[]][];

  const download = async () => {
    setState({ busy: true });
    try {
      if (investigationId) {
        const r = await downloadRecords(investigationId, index, v.title);
        setState({ done: r.truncated ? `Downloaded ${r.rows} rows (your role's limit is ${r.cap}).` : `Downloaded ${r.rows} rows.` });
      } else {
        downloadRows(v.title, ordered, rows);
        setState({ done: `Downloaded ${rows.length} rows.` });
      }
    } catch (e: any) {
      setState({ error: e?.message ?? "Export failed" });
    }
  };

  return (
    <div className="overflow-hidden rounded-lg border bg-white shadow-[var(--shadow-card)]" data-testid="records-view">
      <div className="flex flex-wrap items-center gap-2 px-4 pt-3">
        <Table2 className="size-4 text-blue-600" />
        <span className="text-[13.5px] font-semibold text-slate-800">{v.title}</span>
        <Badge variant="blue">{v.row_count} {v.row_count === 1 ? "record" : "records"}</Badge>
        {v.follow_up && <Badge variant="violet">{v.mode === "analyze" ? "Analysed" : "Narrowed"} from the previous answer</Badge>}
        {v.anchor && !v.anchor.label && <Badge variant="outline">{v.anchor.entity}: {(v.anchor.names ?? []).slice(0, 3).join(", ")}</Badge>}
        {(v.segments ?? []).map((sg: any) => (
          <Badge key={sg.entity} variant="secondary" title={`${sg.matched} ${sg.entity}(s) match`}><Filter className="mr-1 size-3" />on {sg.label} ({sg.matched})</Badge>
        ))}
        {filters.map(([c, vals]) => (
          <Badge key={c} variant="secondary"><Filter className="mr-1 size-3" />{c.replace(/_/g, " ")} = {vals.join(", ")}</Badge>
        ))}
        <Button size="sm" className="ml-auto" onClick={download} disabled={state.busy || !v.row_count} aria-label="Download CSV">
          {state.busy ? <Loader2 className="animate-spin" /> : <Download />} Download CSV
        </Button>
      </div>
      {(state.done || state.error) && (
        <p className={`px-4 pt-1 text-[11.5px] ${state.error ? "text-red-700" : "text-green-700"}`} role="status">{state.error ?? state.done}</p>
      )}
      {breakdowns.length > 0 && (
        <div className="flex flex-wrap gap-x-4 gap-y-1 px-4 pt-2 text-[11.5px] text-slate-600">
          {breakdowns.slice(0, 3).map((b) => (
            <span key={b.column}>
              <b className="font-medium text-slate-700">{b.column.replace(/_/g, " ")}:</b> {b.items.slice(0, 5).map((i) => `${i.count} ${i.value}`).join(" · ")}
            </span>
          ))}
        </div>
      )}
      <div className="px-4 py-2">
        {rows.length > 10 && (
          <div className="relative mb-2 w-64">
            <Search className="absolute left-2 top-2 size-3.5 text-slate-400" />
            <Input className="h-7 pl-7 text-xs" placeholder="Filter these rows" aria-label="Filter rows" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
        )}
        <DataTable columns={preview} rows={shown} maxRows={200} className="max-h-[420px]" emptyText={v.row_count ? "No rows match the filter" : "No matching records"} />
        <p className="mt-1.5 text-[11px] text-muted-foreground">
          {v.row_count > rows.length
            ? `Previewing ${rows.length} of ${v.row_count} records and ${preview.length} of ${columns.length} columns. The CSV has every column${v.truncated ? `, up to the ${v.row_cap}-row policy limit` : " and every record"}.`
            : `${preview.length < columns.length ? `Showing ${preview.length} of ${columns.length} columns; the CSV has all of them.` : "All columns shown."}`}
        </p>
      </div>
      <div className="border-t px-4">
        <Section title="How these records were retrieved" icon={<Database />}>
          <div className="space-y-2 text-xs text-slate-600">
            <p>{v.explanation}</p>
            {(v.data_sources ?? []).length > 0 && <p><b>Sources:</b> {v.data_sources.join(", ")}{v.as_of ? ` · data as of ${v.as_of}` : ""}</p>}
            {v.sql && <SqlBlock sql={v.sql} title="Validated, read-only SQL" maxHeight={220} />}
            {Object.keys(v.params ?? {}).length > 0 && (
              <div data-testid="sql-params">
                <b>Bound parameters</b>
                <ul className="mt-0.5 space-y-0.5 font-mono text-[11px]">
                  {Object.entries(v.params).map(([k, val]) => (
                    <li key={k} className="break-all"><span className="text-violet-700">:{k}</span> = {Array.isArray(val) ? `[${(val as any[]).join(", ")}]` : String(val)}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </Section>
      </div>
    </div>
  );
}

/** Client-side CSV of a table already shown in full. */
export function CsvButton({ name, columns, rows, className }: { name: string; columns?: string[]; rows: Record<string, any>[]; className?: string }) {
  if (!rows?.length) return null;
  return (
    <Button size="sm" variant="outline" className={className} onClick={() => downloadRows(name, columns, rows)} aria-label={`Download ${name} as CSV`}>
      <Download /> CSV
    </Button>
  );
}
