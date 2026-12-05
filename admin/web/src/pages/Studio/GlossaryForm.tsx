/* A form for business glossary terms: definition, synonyms, context, related metrics (from the Metric Registry),
   related entities (from the ontology) and example questions. Edits the same spec the JSON view shows. */
import * as React from "react";
import { useEntities } from "@shared/hooks/queries";
import { useRegistry } from "@shared/hooks/studio";
import { Field, Textarea } from "@shared/components/ui";
import { TagInput } from "@shared/components/common";

export type Spec = Record<string, any>;

export function GlossaryForm({ spec, onChange, disabled, termName }: { spec: Spec; onChange: (s: Spec) => void; disabled?: boolean; termName?: string }) {
  const metrics = useRegistry("metric");
  const entities = useEntities();
  const set = (patch: Spec) => onChange({ ...spec, ...patch });
  const metricOptions = (metrics.data ?? []).map((m) => ({ value: m.key, label: m.name, note: m.published_version ? `live v${m.published_version}` : "not published" }));
  const entityOptions = (entities.data ?? []).map((e) => ({ value: e.key, label: e.name, note: e.domain ?? undefined }));
  const dupName = termName && (spec.synonyms ?? []).some((s: string) => s.toLowerCase() === termName.toLowerCase());
  return (
    <div className="grid gap-3 md:grid-cols-2" data-testid="glossary-form">
      <Field label="Definition" className="md:col-span-2">
        <Textarea rows={3} value={spec.definition ?? ""} disabled={disabled} onChange={(e) => set({ definition: e.target.value })} />
      </Field>
      <Field label="Synonyms" className="md:col-span-2" hint={dupName ? "The term's own name does not need to be a synonym." : "Press Enter or comma after each one."}>
        <TagInput value={spec.synonyms ?? []} onChange={(v) => set({ synonyms: v })} disabled={disabled} placeholder="e.g. aged vulnerability, stale vulnerabilities" />
      </Field>
      <Field label="Related metrics" hint="Pick from the Metric Registry">
        <TagInput value={spec.related_metrics ?? []} onChange={(v) => set({ related_metrics: v })} options={metricOptions} restrict={!metrics.isError}
          disabled={disabled} placeholder="Search metrics" unknownLabel="not in the Metric Registry" />
      </Field>
      <Field label="Related entities" hint="Pick from the ontology">
        <TagInput value={spec.related_entities ?? []} onChange={(v) => set({ related_entities: v })} options={entityOptions} restrict={!entities.isError}
          disabled={disabled} placeholder="Search entities" unknownLabel="not in the ontology" />
      </Field>
      <Field label="Context" className="md:col-span-2" hint="Optional">
        <Textarea rows={2} value={spec.context ?? ""} disabled={disabled} onChange={(e) => set({ context: e.target.value })} />
      </Field>
      <Field label="Example questions" className="md:col-span-2" hint="One per line">
        <LinesInput value={spec.examples ?? []} disabled={disabled} onChange={(v) => set({ examples: v })} />
      </Field>
    </div>
  );
}

/** One value per line; keeps blank lines while typing. */
function LinesInput({ value, onChange, disabled, id }: { value: string[]; onChange: (v: string[]) => void; disabled?: boolean; id?: string }) {
  const clean = (t: string) => t.split("\n").map((x) => x.trim()).filter(Boolean);
  const [text, setText] = React.useState(value.join("\n"));
  React.useEffect(() => {
    if (JSON.stringify(clean(text)) !== JSON.stringify(value)) setText(value.join("\n"));
  }, [JSON.stringify(value)]);
  return <Textarea id={id} rows={3} value={text} disabled={disabled} onChange={(e) => { setText(e.target.value); onChange(clean(e.target.value)); }} />;
}
