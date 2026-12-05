import { Plus, Trash2 } from "lucide-react";
import { Button, Field, Input, NativeSelect } from "@shared/components/ui";

/** Builds a metric service request (output, filters, dimension, period, paging) from the metric's own definition. */
const OUTPUTS = ["value", "breakdown", "trend", "raw"] as const;
const PERIODS = ["day", "week", "month", "quarter"];
const DEFAULT_OPS: Record<string, string[]> = {
  string: ["eq", "ne", "in", "contains"], enum: ["eq", "ne", "in", "not_in"], number: ["eq", "gt", "gte", "lt", "lte", "between"],
  date: ["gte", "lte", "between"], boolean: ["eq"],
};
const OP_LABEL: Record<string, string> = {
  eq: "=", ne: "≠", gt: ">", gte: "≥", lt: "<", lte: "≤", in: "in", not_in: "not in", between: "between", contains: "contains", is_null: "is empty",
};

type Param = { name: string; label?: string; type?: string; operators?: string[]; values?: string[] };
type Filter = { field: string; op: string; value: any };

export function metricContract(spec: any) {
  const src = spec?.source?.type && spec.source.type !== "sql" ? spec.source.type : "sql";
  let outputs: string[] = spec?.outputs ?? (src === "sql"
    ? OUTPUTS.filter((o) => o !== "raw" || spec?.raw?.columns?.length)
    : Object.keys(spec?.source?.outputs ?? {}));
  if (src === "sql" && spec?.time_mode === "none") outputs = outputs.filter((o) => o !== "trend");
  const params: Param[] = [...(spec?.parameters ?? [])];
  for (const name of Object.keys(spec?.filters ?? {})) if (!params.some((p) => p.name === name)) params.push({ name, type: "string" });
  return { source: src, outputs, params, dimensions: Object.entries(spec?.dimensions ?? {}).map(([k, v]: any) => ({ key: k, label: v?.label ?? k })),
    rawColumns: (spec?.raw?.columns ?? []).map((c: any) => c.name as string) };
}

function toText(v: any) {
  return Array.isArray(v) ? v.join(", ") : v ?? "";
}
function fromText(op: string, type: string | undefined, text: string): any {
  const one = (s: string) => (type === "number" && s.trim() !== "" && !isNaN(Number(s)) ? Number(s) : type === "boolean" ? s === "true" : s.trim());
  if (op === "in" || op === "not_in" || op === "between") return text.split(",").map(one).filter((x) => x !== "");
  return one(text);
}

export function MetricRetrievalForm({ spec, params, onChange }: { spec: any; params: Record<string, any>; onChange: (p: Record<string, any>) => void }) {
  const c = metricContract(spec);
  const output = params.output ?? "";
  const filters: Filter[] = Array.isArray(params.filters) ? params.filters
    : Object.entries(params.filters ?? {}).map(([field, value]) => ({ field, op: Array.isArray(value) ? "in" : "eq", value }));
  const set = (patch: Record<string, any>) => {
    const next: Record<string, any> = { ...params, ...patch };
    for (const k of Object.keys(next)) if (next[k] === "" || next[k] === undefined || (Array.isArray(next[k]) && !next[k].length)) delete next[k];
    onChange(next);
  };
  const setFilter = (i: number, f: Partial<Filter>) => set({ filters: filters.map((x, j) => (j === i ? { ...x, ...f } : x)) });
  const paramOf = (name: string) => c.params.find((p) => p.name === name);

  return (
    <div className="space-y-3 rounded-md border bg-slate-50/60 p-3 text-xs">
      <div className="text-slate-600">Source: <span className="font-medium uppercase">{c.source}</span>{spec?.source?.data_source ? ` · ${spec.source.data_source}` : ""}.
        {" "}Pick an output to test the retrieval contract, or leave it empty for the classic computation with comparison.</div>
      <div className="grid gap-3 md:grid-cols-4">
        <Field label="Output">
          <NativeSelect value={output} onChange={(e) => set({ output: e.target.value })}>
            <option value="">(classic test)</option>
            {c.outputs.map((o) => <option key={o} value={o}>{o}</option>)}
          </NativeSelect>
        </Field>
        <Field label="Dimension">
          <NativeSelect value={params.dimension ?? ""} onChange={(e) => set({ dimension: e.target.value })}>
            <option value="">(none)</option>
            {c.dimensions.map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
          </NativeSelect>
        </Field>
        {output === "trend" && (
          <Field label="Period">
            <NativeSelect value={params.period ?? "month"} onChange={(e) => set({ period: e.target.value })}>
              {PERIODS.map((p) => <option key={p} value={p}>{p}</option>)}
            </NativeSelect>
          </Field>
        )}
        <Field label="Window (days)">
          <Input type="number" min={1} value={params.window_days ?? ""} placeholder={String(spec?.time_window_days ?? "")}
            onChange={(e) => set({ window_days: e.target.value ? Number(e.target.value) : "" })} />
        </Field>
      </div>
      {output === "raw" && (
        <div className="grid gap-3 md:grid-cols-4">
          <Field label="Page"><Input type="number" min={1} value={params.page ?? 1} onChange={(e) => set({ page: Number(e.target.value) || 1 })} /></Field>
          <Field label="Page size"><Input type="number" min={1} value={params.page_size ?? spec?.raw?.page_size ?? 50} onChange={(e) => set({ page_size: Number(e.target.value) || "" })} /></Field>
          <Field label="Sort by">
            <NativeSelect value={params.sort ?? ""} onChange={(e) => set({ sort: e.target.value })}>
              <option value="">(default order)</option>
              {c.rawColumns.map((n: string) => <option key={n} value={n}>{n}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Direction">
            <NativeSelect value={params.descending ? "desc" : "asc"} onChange={(e) => set({ descending: e.target.value === "desc" })}>
              <option value="asc">ascending</option><option value="desc">descending</option>
            </NativeSelect>
          </Field>
        </div>
      )}
      <div className="space-y-2">
        <div className="font-semibold text-slate-700">Filters</div>
        {filters.map((f, i) => {
          const p = paramOf(f.field);
          const ops = p?.operators ?? DEFAULT_OPS[p?.type ?? "string"] ?? ["eq"];
          return (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <NativeSelect aria-label="Filter field" className="w-44" value={f.field} onChange={(e) => setFilter(i, { field: e.target.value, op: (paramOf(e.target.value)?.operators ?? ["eq"])[0], value: "" })}>
                {c.params.map((x) => <option key={x.name} value={x.name}>{x.label ?? x.name}</option>)}
              </NativeSelect>
              <NativeSelect aria-label="Operator" className="w-28" value={f.op} onChange={(e) => setFilter(i, { op: e.target.value })}>
                {ops.map((o) => <option key={o} value={o}>{OP_LABEL[o] ?? o}</option>)}
              </NativeSelect>
              {p?.type === "enum" && (f.op === "eq" || f.op === "ne") ? (
                <NativeSelect aria-label="Value" className="w-44" value={f.value ?? ""} onChange={(e) => setFilter(i, { value: e.target.value })}>
                  <option value="">—</option>{(p.values ?? []).map((v) => <option key={v} value={v}>{v}</option>)}
                </NativeSelect>
              ) : f.op === "is_null" ? null : (
                <Input aria-label="Value" className="w-56" value={toText(f.value)}
                  placeholder={f.op === "between" ? "from, to" : f.op === "in" || f.op === "not_in" ? (p?.values ?? ["a", "b"]).join(", ") : p?.type === "date" ? "YYYY-MM-DD" : ""}
                  onChange={(e) => setFilter(i, { value: fromText(f.op, p?.type, e.target.value) })} />
              )}
              <Button size="sm" variant="ghost" aria-label="Remove filter" onClick={() => set({ filters: filters.filter((_, j) => j !== i) })}><Trash2 /></Button>
            </div>
          );
        })}
        {c.params.length > 0 ? (
          <Button size="sm" variant="outline" onClick={() => {
            const p = c.params[0];
            set({ filters: [...filters, { field: p.name, op: (p.operators ?? DEFAULT_OPS[p.type ?? "string"] ?? ["eq"])[0], value: "" }] });
          }}><Plus /> Add filter</Button>
        ) : <p className="text-slate-500">This metric defines no filter parameters.</p>}
      </div>
    </div>
  );
}
