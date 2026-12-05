import * as React from "react";
import { HELP } from "@/help/fieldHelp";
import { useDomains, useTables, useApiMutation } from "@shared/hooks/queries";
import { api } from "@shared/services/api";
import type { Entity } from "@shared/types";
import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect, Switch, Table, TBody, TD, TH, THead, TR, Textarea, FieldHelpProvider, InfoTip } from "@shared/components/ui";
import { ListInput } from "@shared/components/common";

const EMPTY = { key: "", name: "", domain: "vulnerability", secondary_domains: [] as string[], description: "", business_definition: "", synonyms: [] as string[], provider: "postgres", source_table: "", primary_key: "", display_attribute: "" };

export function EntityEditor({ open, onOpenChange, entity, onSaved }: { open: boolean; onOpenChange: (v: boolean) => void; entity?: Entity | null; onSaved?: (e: Entity) => void }) {
  const domains = useDomains();
  const tables = useTables();
  const [f, setF] = React.useState({ ...EMPTY });
  const [attrs, setAttrs] = React.useState<Entity["attributes"]>([]);

  React.useEffect(() => {
    if (!open) return;
    if (entity) {
      setF({ key: entity.key, name: entity.name, domain: entity.domain, secondary_domains: entity.secondary_domains ?? [], description: entity.description ?? "", business_definition: entity.business_definition ?? "", synonyms: entity.synonyms ?? [], provider: entity.provider, source_table: entity.source_table, primary_key: entity.primary_key, display_attribute: entity.display_attribute ?? "" });
      setAttrs(entity.attributes ?? []);
    } else {
      setF({ ...EMPTY });
      setAttrs([]);
    }
  }, [open, entity]);

  const table = (tables.data ?? []).find((t) => t.table === f.source_table);
  const columns = table?.columns ?? [];

  const save = useApiMutation(
    () => {
      const body = {
        ...f,
        key: entity ? undefined : f.key || undefined,
        display_attribute: f.display_attribute || null,
        attributes: entity ? attrs.map((a) => ({ name: a.name, column_name: a.column_name, data_type: a.data_type, description: a.description, synonyms: a.synonyms, is_important: a.is_important })) : null,
      };
      return entity ? api.put<Entity>(`/api/ontology/entities/${entity.key}`, body) : api.post<Entity>("/api/ontology/entities", body);
    },
    {
      invalidate: [["entities"], ["graph"], ["entity"], ["tables"], ["domains"]],
      success: (e) => `Entity “${e.name}” saved`,
      onSuccess: (e) => {
        onOpenChange(false);
        onSaved?.(e);
      },
    },
  );

  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });

  return (
    <FieldHelpProvider help={HELP.ontologyEntity}>
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>{entity ? `Edit entity: ${entity.name}` : "New ontology entity"}</DialogTitle>
          <DialogDescription>Map a business concept to a physical table. Attributes are discovered from the table's columns; describe them to help the agent resolve questions.</DialogDescription>
        </DialogHeader>
        <div className="grid max-h-[65vh] gap-3 overflow-y-auto pr-1 sm:grid-cols-2">
          <Field label="Name">
            <Input value={f.name} onChange={set("name")} placeholder="Risk Exception" />
          </Field>
          <Field label="Key" hint={entity ? "Keys cannot change" : "Lower-case identifier; derived from the name if empty"}>
            <Input value={f.key} onChange={set("key")} disabled={!!entity} placeholder="risk_exception" />
          </Field>
          <Field label="Primary domain">
            <NativeSelect value={f.domain} onChange={set("domain")}>
              {(domains.data ?? []).map((d) => (
                <option key={d.key} value={d.key}>
                  {d.name}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Secondary domains" hint="Comma-separated domain keys">
            <ListInput value={f.secondary_domains} onChange={(v) => setF({ ...f, secondary_domains: v })} placeholder="third_party" />
          </Field>
          <Field label="Description" className="sm:col-span-2">
            <Textarea rows={2} value={f.description} onChange={set("description")} />
          </Field>
          <Field label="Business definition" className="sm:col-span-2">
            <Textarea rows={2} value={f.business_definition} onChange={set("business_definition")} />
          </Field>
          <Field label="Synonyms" hint="Words analysts use for this concept">
            <ListInput value={f.synonyms} onChange={(v) => setF({ ...f, synonyms: v })} placeholder="exception, waiver, accepted risk" />
          </Field>
          <Field label="Data provider">
            <NativeSelect value={f.provider} onChange={set("provider")}>
              <option value="postgres">PostgreSQL</option>
              <option value="starburst" disabled>
                Starburst / Trino (not configured)
              </option>
              <option value="snowflake" disabled>
                Snowflake (not configured)
              </option>
            </NativeSelect>
          </Field>
          <Field label="Source table">
            <NativeSelect value={f.source_table} onChange={(e) => setF({ ...f, source_table: e.target.value, primary_key: "", display_attribute: "" })}>
              <option value="">Select a table…</option>
              {(tables.data ?? []).map((t) => (
                <option key={t.table} value={t.table}>
                  {t.table}
                  {t.entity ? ` (mapped: ${t.entity})` : t.registered ? "" : " (unregistered)"}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Primary key">
              <NativeSelect value={f.primary_key} onChange={set("primary_key")}>
                <option value="">—</option>
                {columns.map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.name}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Display attribute">
              <NativeSelect value={f.display_attribute} onChange={set("display_attribute")}>
                <option value="">—</option>
                {columns.map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.name}
                  </option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          {!entity && columns.length > 0 && (
            <div className="rounded-md border bg-slate-50 p-2.5 text-xs text-slate-600 sm:col-span-2">
              {columns.length} attributes will be created from the table columns: {columns.map((c) => c.name).join(", ")}. You can describe them after saving.
            </div>
          )}
          {entity && attrs.length > 0 && (
            <div className="sm:col-span-2">
              <div className="mb-1 text-xs font-medium text-slate-700">Attributes</div>
              <div className="overflow-hidden rounded-md border">
                <Table>
                  <THead>
                    <TR>
                      <TH>Column</TH>
                      <TH>Type</TH>
                      <TH><span className="inline-flex items-center gap-1">Description <InfoTip label="Attribute description" content="What the column means in business terms. The agent uses it to match analysts' wording to this attribute." /></span></TH>
                      <TH><span className="inline-flex items-center gap-1">Synonyms <InfoTip label="Attribute synonyms" content="Other words analysts use for this attribute, e.g. tier or business criticality for criticality." /></span></TH>
                      <TH><span className="inline-flex items-center gap-1">Key <InfoTip label="Key attribute" content="Mark the attributes that matter most for analysis. They are shown first and preferred when the agent describes records." /></span></TH>
                    </TR>
                  </THead>
                  <TBody>
                    {attrs.map((a, i) => (
                      <TR key={a.column_name}>
                        <TD className="font-mono text-xs">{a.column_name}</TD>
                        <TD className="text-xs">{a.data_type}</TD>
                        <TD>
                          <Input value={a.description ?? ""} onChange={(e) => setAttrs(attrs.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)))} className="h-7" />
                        </TD>
                        <TD>
                          <ListInput value={a.synonyms ?? []} onChange={(v) => setAttrs(attrs.map((x, j) => (j === i ? { ...x, synonyms: v } : x)))} className="h-7" />
                        </TD>
                        <TD>
                          <Switch checked={a.is_important} onCheckedChange={(v) => setAttrs(attrs.map((x, j) => (j === i ? { ...x, is_important: v } : x)))} />
                        </TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              </div>
            </div>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button disabled={save.isPending || !f.name || !f.source_table || !f.primary_key} onClick={() => save.mutate(undefined)}>
            {entity ? "Save changes" : "Create entity"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
    </FieldHelpProvider>
  );
}
