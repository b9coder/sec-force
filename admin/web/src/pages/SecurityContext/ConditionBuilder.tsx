/* A structured editor for security context conditions: nested any/all groups of attribute, related-entity,
   classification, metric and estate rules. Attributes come from the ontology, so SMEs pick rather than type them;
   an attribute the data does not have can still be entered and is reported as missing data, never assumed. */
import { Plus, Trash2 } from "lucide-react";
import { Button, InfoTip, Input, NativeSelect } from "@shared/components/ui";
import { cn } from "@shared/lib/utils";
import { type ContextMeta, type Group, type Rule, type RuleKind, isGroup, ruleKind } from "./model";

const BLANK: Record<RuleKind, Rule> = {
  attribute: { attribute: "", operator: "eq", value: "" },
  classification: { classification: "" },
  metric: { metric: "", operator: "gt", value: 0 },
  estate: { estate: "top_share", metric: "count", classifications: [], top_n: 5, operator: "gte", value: 0.5 },
};

function parseValue(raw: string, op: string): any {
  if (op === "in" || op === "not_in") return raw.split(",").map((s) => s.trim()).filter(Boolean).map((s) => (s !== "" && !isNaN(Number(s)) ? Number(s) : s));
  if (raw.trim() !== "" && !isNaN(Number(raw))) return Number(raw);
  return raw;
}
const showValue = (v: any) => (Array.isArray(v) ? v.join(", ") : v ?? "");

function RuleEditor({ rule, entity, meta, onChange, onRemove, disabled }: { rule: Rule; entity?: string; meta: ContextMeta; onChange: (r: Rule) => void; onRemove: () => void; disabled?: boolean }) {
  const kind = ruleKind(rule);
  const ops = meta.operators;
  const needsValue = ops.find((o) => o.key === rule.operator)?.needs_value ?? true;
  const ent = meta.entities.find((e) => e.key === (rule.entity || entity));
  const subject = meta.entities.find((e) => e.key === entity);
  const related = subject?.related ?? [];
  const attrKnown = !rule.attribute || !!ent?.attributes.some((a) => a.name === rule.attribute);
  const set = (patch: Rule) => onChange({ ...rule, ...patch });
  const opSelect = (
    <NativeSelect className="h-8 w-40 text-xs" value={rule.operator ?? "eq"} disabled={disabled} onChange={(e) => set({ operator: e.target.value })} aria-label="Operator">
      {ops.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
    </NativeSelect>
  );
  const valueInput = needsValue && (
    <Input className="h-8 w-44 text-xs" value={showValue(rule.value)} disabled={disabled} placeholder={rule.operator === "in" || rule.operator === "not_in" ? "a, b, c" : "value or estate_median"}
      onChange={(e) => set({ value: parseValue(e.target.value, rule.operator) })} aria-label="Value" />
  );
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-md border bg-white px-2 py-1.5" data-testid="condition-rule">
      <NativeSelect className="h-8 w-32 text-xs" value={kind} disabled={disabled} onChange={(e) => onChange({ ...BLANK[e.target.value as RuleKind] })} aria-label="Rule type">
        <option value="attribute">Attribute</option>
        <option value="classification">Classification</option>
        <option value="metric">Metric</option>
        <option value="estate">Estate measure</option>
      </NativeSelect>
      {kind === "attribute" && (
        <>
          <NativeSelect className="h-8 w-40 text-xs" value={rule.entity ?? ""} disabled={disabled} onChange={(e) => set({ entity: e.target.value || undefined })} aria-label="Entity">
            <option value="">{entity ? `this ${entity.replace(/_/g, " ")}` : "this record"}</option>
            {related.map((r) => <option key={r} value={r}>related {r.replace(/_/g, " ")}</option>)}
          </NativeSelect>
          <Input className={cn("h-8 w-44 font-mono text-xs", !attrKnown && "border-amber-400")} list={`attrs-${ent?.key ?? "none"}`} value={rule.attribute ?? ""} disabled={disabled}
            onChange={(e) => set({ attribute: e.target.value })} placeholder="attribute" aria-label="Attribute" />
          <datalist id={`attrs-${ent?.key ?? "none"}`}>{(ent?.attributes ?? []).map((a) => <option key={a.name} value={a.name}>{a.type}</option>)}</datalist>
          {opSelect}
          {valueInput}
          {!attrKnown && <span className="text-[11px] text-amber-700">not in the data: reported as missing</span>}
        </>
      )}
      {kind === "classification" && (
        <>
          <NativeSelect className="h-8 w-56 text-xs" value={rule.classification ?? ""} disabled={disabled} onChange={(e) => set({ classification: e.target.value })} aria-label="Classification">
            <option value="">choose a classification</option>
            {meta.classifications.map((c) => <option key={c.label} value={c.label}>{c.term} ({c.status.replace("_", " ")})</option>)}
          </NativeSelect>
          <NativeSelect className="h-8 w-40 text-xs" value={rule.entity ?? ""} disabled={disabled} onChange={(e) => set({ entity: e.target.value || undefined })} aria-label="Of entity">
            <option value="">of this record</option>
            {related.map((r) => <option key={r} value={r}>of the related {r.replace(/_/g, " ")}</option>)}
          </NativeSelect>
        </>
      )}
      {kind === "metric" && (
        <>
          <Input className="h-8 w-44 font-mono text-xs" value={rule.metric ?? ""} disabled={disabled} onChange={(e) => set({ metric: e.target.value })} placeholder="metric, e.g. backlog_growth" aria-label="Metric" />
          {rule.metric === "count" && (
            <Input className="h-8 w-56 text-xs" value={(rule.classifications ?? []).join(", ")} disabled={disabled} placeholder="classifications to count"
              onChange={(e) => set({ classifications: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} aria-label="Classifications" />
          )}
          {opSelect}
          {valueInput}
        </>
      )}
      {kind === "estate" && (
        <>
          <span className="text-xs text-slate-600">share of</span>
          <Input className="h-8 w-28 font-mono text-xs" value={rule.metric ?? ""} disabled={disabled} onChange={(e) => set({ metric: e.target.value })} aria-label="Metric" />
          {rule.metric === "count" && (
            <Input className="h-8 w-56 text-xs" value={(rule.classifications ?? []).join(", ")} disabled={disabled} placeholder="classifications"
              onChange={(e) => set({ classifications: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} aria-label="Classifications" />
          )}
          <span className="text-xs text-slate-600">in the top</span>
          <Input className="h-8 w-16 text-xs" type="number" value={rule.top_n ?? 5} disabled={disabled} onChange={(e) => set({ top_n: Number(e.target.value) })} aria-label="Top N" />
          {opSelect}
          {valueInput}
        </>
      )}
      {!disabled && (
        <Button size="icon-sm" variant="ghost" className="ml-auto text-slate-400 hover:text-red-600" onClick={onRemove} aria-label="Remove rule">
          <Trash2 />
        </Button>
      )}
    </div>
  );
}

export function ConditionBuilder({ value, onChange, entity, meta, disabled, depth = 0, onRemove }: {
  value: Group; onChange: (g: Group) => void; entity?: string; meta: ContextMeta; disabled?: boolean; depth?: number; onRemove?: () => void;
}) {
  const rules = value.rules ?? [];
  const setAt = (i: number, r: Rule | Group) => onChange({ ...value, rules: rules.map((x, j) => (j === i ? r : x)) });
  const removeAt = (i: number) => onChange({ ...value, rules: rules.filter((_, j) => j !== i) });
  return (
    <div className={cn("space-y-1.5 rounded-md border p-2", depth ? "border-dashed bg-slate-50/60" : "bg-slate-50")} data-testid="condition-group">
      <div className="flex items-center gap-2 text-xs">
        <span className="text-slate-600">Match</span>
        <NativeSelect className="h-7 w-24 text-xs" value={value.match} disabled={disabled} onChange={(e) => onChange({ ...value, match: e.target.value as Group["match"] })} aria-label="Match">
          <option value="any">any</option>
          <option value="all">all</option>
        </NativeSelect>
        <span className="text-slate-600">of these conditions</span>
        {depth === 0 && (
          <InfoTip label="Conditions" content={<>
            <b>any</b>: at least one condition must hold; <b>all</b>: every condition must hold. Groups can be nested.<br />
            <b>Attribute</b>: a column of this record or of a related record. <b>Classification</b>: another definition's classification.
            <b> Metric</b>: an application metric compared with a value or estate_median / estate_p75 / estate_p90.
            <b> Estate measure</b>: how concentrated a measure is across the top N applications.<br />
            Values: one value, or a comma-separated list for "is one of".
          </>} />
        )}
        {onRemove && !disabled && (
          <Button size="icon-sm" variant="ghost" className="ml-auto text-slate-400 hover:text-red-600" onClick={onRemove} aria-label="Remove group"><Trash2 /></Button>
        )}
      </div>
      {rules.map((r, i) =>
        isGroup(r) ? (
          <ConditionBuilder key={i} value={r} onChange={(g) => setAt(i, g)} entity={entity} meta={meta} disabled={disabled} depth={depth + 1} onRemove={() => removeAt(i)} />
        ) : (
          <RuleEditor key={i} rule={r} entity={entity} meta={meta} disabled={disabled} onChange={(x) => setAt(i, x)} onRemove={() => removeAt(i)} />
        ),
      )}
      {!rules.length && <p className="text-[11px] text-slate-500">No conditions: the agent uses the definition text only.</p>}
      {!disabled && (
        <div className="flex gap-1.5">
          <Button size="sm" variant="outline" onClick={() => onChange({ ...value, rules: [...rules, { ...BLANK.attribute }] })}><Plus /> Condition</Button>
          {depth < 2 && <Button size="sm" variant="ghost" onClick={() => onChange({ ...value, rules: [...rules, { match: "all", rules: [] }] })}><Plus /> Group</Button>}
        </div>
      )}
    </div>
  );
}
