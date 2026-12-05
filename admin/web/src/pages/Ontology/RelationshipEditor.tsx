import * as React from "react";
import { HELP } from "@/help/fieldHelp";
import { CheckCircle2, ShieldCheck, XCircle } from "lucide-react";
import { useApiMutation, useDomains, useEntities } from "@shared/hooks/queries";
import { api } from "@shared/services/api";
import type { Relationship } from "@shared/types";
import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect, Switch, Textarea, FieldHelpProvider } from "@shared/components/ui";
import { DataTable } from "@shared/components/common";

type Validation = { ok: boolean; errors: string[]; tables: string[]; columns: string[]; sample: Record<string, any>[] };

export function RelationshipEditor({
  open,
  onOpenChange,
  relationship,
  preset,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  relationship?: Relationship | null;
  preset?: { source?: string; target?: string } | null;
  onSaved?: (r: Relationship) => void;
}) {
  const entities = useEntities();
  const domains = useDomains();
  const byKey = React.useMemo(() => Object.fromEntries((entities.data ?? []).map((e) => [e.key, e])), [entities.data]);
  const [f, setF] = React.useState({ name: "", source_entity: "", target_entity: "", description: "", cardinality: "one-to-many", domain: "vulnerability", active: true });
  const [impl, setImpl] = React.useState({ provider: "postgres", query_template: "", source_key: "", target_key: "" });
  const [val, setVal] = React.useState<Validation | null>(null);
  const [validating, setValidating] = React.useState(false);

  React.useEffect(() => {
    if (!open) return;
    setVal(null);
    if (relationship) {
      setF({ name: relationship.name, source_entity: relationship.source_entity, target_entity: relationship.target_entity, description: relationship.description ?? "", cardinality: relationship.cardinality, domain: relationship.domain, active: relationship.active });
      const i = relationship.implementation;
      setImpl({ provider: i?.provider ?? "postgres", query_template: i?.query_template ?? "", source_key: i?.source_key ?? "", target_key: i?.target_key ?? "" });
    } else {
      const s = preset?.source ?? "";
      const t = preset?.target ?? "";
      setF({ name: "", source_entity: s, target_entity: t, description: "", cardinality: "one-to-many", domain: byKey[s]?.domain ?? "vulnerability", active: true });
      setImpl({ provider: "postgres", query_template: "", source_key: byKey[s]?.primary_key ?? "", target_key: byKey[t]?.primary_key ?? "" });
    }
  }, [open, relationship, preset, byKey]);

  const src = byKey[f.source_entity];
  const tgt = byKey[f.target_entity];

  function scaffold() {
    if (!src || !tgt) return;
    const sql = `SELECT s.${src.primary_key}, t.${tgt.primary_key}\nFROM ${src.source_table} s\nJOIN ${tgt.source_table} t\n  ON t.<join_column> = s.<join_column>`;
    setImpl({ ...impl, query_template: sql, source_key: src.primary_key, target_key: tgt.primary_key });
  }

  async function validate() {
    setValidating(true);
    try {
      setVal(await api.post<Validation>("/api/ontology/relationships/validate", impl));
    } catch (e: any) {
      setVal({ ok: false, errors: [e.message], tables: [], columns: [], sample: [] });
    } finally {
      setValidating(false);
    }
  }

  const save = useApiMutation(
    () => {
      const body = { ...f, name: f.name.toUpperCase().replace(/[^A-Z0-9_]/g, "_"), implementation: impl.query_template.trim() ? impl : null };
      return relationship ? api.put<Relationship>(`/api/ontology/relationships/${relationship.id}`, body) : api.post<Relationship>("/api/ontology/relationships", body);
    },
    {
      invalidate: [["relationships"], ["graph"], ["entity"], ["entities"]],
      success: (r) => `Relationship ${r.key} saved`,
      onSuccess: (r) => {
        onOpenChange(false);
        onSaved?.(r);
      },
    },
  );

  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const entityOptions = (entities.data ?? []).slice().sort((a, b) => a.name.localeCompare(b.name));

  return (
    <FieldHelpProvider help={HELP.ontologyRelationship}>
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>{relationship ? `Edit relationship ${relationship.key}` : "New relationship"}</DialogTitle>
          <DialogDescription>
            The semantic relationship (what it means) is stored separately from its query-backed implementation (how it resolves). Implementation SQL must be a single read-only SELECT over allowlisted tables, and is versioned on change.
          </DialogDescription>
        </DialogHeader>
        <div className="grid max-h-[65vh] gap-3 overflow-y-auto pr-1 sm:grid-cols-3">
          <Field label="Source entity">
            <NativeSelect value={f.source_entity} onChange={(e) => setF({ ...f, source_entity: e.target.value, domain: byKey[e.target.value]?.domain ?? f.domain })}>
              <option value="">Select…</option>
              {entityOptions.map((e) => (
                <option key={e.key} value={e.key}>
                  {e.name}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Relationship name" hint="UPPER_SNAKE, e.g. HAS_EXCEPTION">
            <Input value={f.name} onChange={set("name")} placeholder="HAS_EXCEPTION" />
          </Field>
          <Field label="Target entity">
            <NativeSelect value={f.target_entity} onChange={set("target_entity")}>
              <option value="">Select…</option>
              {entityOptions.map((e) => (
                <option key={e.key} value={e.key}>
                  {e.name}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Cardinality">
            <NativeSelect value={f.cardinality} onChange={set("cardinality")}>
              {["one-to-one", "one-to-many", "many-to-one", "many-to-many"].map((c) => (
                <option key={c}>{c}</option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Domain">
            <NativeSelect value={f.domain} onChange={set("domain")}>
              {(domains.data ?? []).map((d) => (
                <option key={d.key} value={d.key}>
                  {d.name}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Active">
            <div className="flex h-8 items-center gap-2 text-xs text-slate-600">
              <Switch checked={f.active} onCheckedChange={(v) => setF({ ...f, active: v })} />
              {f.active ? "Used by the agent" : "Ignored by the agent"}
            </div>
          </Field>
          <Field label="Description" className="sm:col-span-3">
            <Textarea rows={2} value={f.description} onChange={set("description")} placeholder="What this relationship means in business terms" />
          </Field>

          <div className="space-y-2 rounded-md border bg-slate-50/70 p-3 sm:col-span-3">
            <div className="flex items-center justify-between">
              <div className="text-[13px] font-semibold text-slate-800">Implementation</div>
              <Button size="sm" variant="ghost" onClick={scaffold} disabled={!src || !tgt}>
                Scaffold join SQL
              </Button>
            </div>
            <Textarea
              rows={7}
              className="font-mono text-[12px]"
              value={impl.query_template}
              onChange={(e) => {
                setImpl({ ...impl, query_template: e.target.value });
                setVal(null);
              }}
              placeholder={"SELECT v.vulnerability_id, x.exception_id\nFROM secdata.vulnerabilities v\nJOIN secdata.risk_exceptions x ON x.vulnerability_id = v.vulnerability_id"}
            />
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Source key column" hint={src ? `IDs of ${src.name}` : undefined}>
                <Input value={impl.source_key} onChange={(e) => setImpl({ ...impl, source_key: e.target.value })} />
              </Field>
              <Field label="Target key column" hint={tgt ? `IDs of ${tgt.name}` : undefined}>
                <Input value={impl.target_key} onChange={(e) => setImpl({ ...impl, target_key: e.target.value })} />
              </Field>
              <Field label="Provider">
                <NativeSelect value={impl.provider} onChange={(e) => setImpl({ ...impl, provider: e.target.value })}>
                  <option value="postgres">PostgreSQL</option>
                </NativeSelect>
              </Field>
            </div>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="secondary" onClick={validate} disabled={!impl.query_template.trim() || validating}>
                <ShieldCheck /> Validate & preview
              </Button>
              {val && (val.ok ? <span className="inline-flex items-center gap-1 text-xs text-green-700"><CheckCircle2 className="size-3.5" /> Valid · reads {val.tables.join(", ")}</span> : <span className="inline-flex items-center gap-1 text-xs text-red-700"><XCircle className="size-3.5" /> Invalid</span>)}
            </div>
            {val && !val.ok && (
              <ul className="list-disc pl-5 text-xs text-red-700">
                {val.errors.map((e, i) => (
                  <li key={i}>{e}</li>
                ))}
              </ul>
            )}
            {val?.ok && <DataTable columns={val.columns} rows={val.sample} maxRows={5} />}
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button disabled={save.isPending || !f.name || !f.source_entity || !f.target_entity} onClick={() => save.mutate(undefined)}>
            {relationship ? "Save changes" : "Create relationship"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
    </FieldHelpProvider>
  );
}
