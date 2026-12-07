import * as React from "react";
import { useApiMutation, useDomains, useEntities, usePlaybooks, useRelationships } from "@shared/hooks/queries";
import { api } from "@shared/services/api";
import { ANALYTICS_TYPES, type AnalyticsType, type Capability } from "@shared/types";
import { PERSPECTIVES } from "@shared/components/insights/Perspective";
import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect, Textarea } from "@shared/components/ui";
import { ListInput } from "@shared/components/common";

const BLANK: Partial<Capability> = {
  name: "", domain: "vulnerability", description: "", business_objective: "", required_entities: [], required_relationships: [], required_attributes: [],
  methodology: "", time_windows: [30, 90], dimensions: [], detection_criteria: "", playbook_key: "ranked_entity_analysis", parameters: {}, expected_output: {},
  recommended_actions: [], keywords: [], example_questions: [], priority: 50, status: "draft",
  analytics_type: "descriptive", analytics_perspectives: ["descriptive"], business_questions: [], limitations: [], confidence_requirements: [],
};

export function CapabilityForm({ open, onOpenChange, capability, onSaved }: { open: boolean; onOpenChange: (v: boolean) => void; capability?: Capability | null; onSaved?: (c: Capability) => void }) {
  const domains = useDomains();
  const playbooks = usePlaybooks();
  const entities = useEntities();
  const rels = useRelationships();
  const [f, setF] = React.useState<Partial<Capability>>(BLANK);
  const [params, setParams] = React.useState("{}");
  const [paramErr, setParamErr] = React.useState<string | null>(null);
  const [note, setNote] = React.useState("");

  React.useEffect(() => {
    if (!open) return;
    const src = capability ?? BLANK;
    setF({ ...src });
    setParams(JSON.stringify(src.parameters ?? {}, null, 2));
    setParamErr(null);
    setNote("");
  }, [open, capability]);

  const save = useApiMutation(
    () => {
      const body: any = { ...f, parameters: JSON.parse(params), change_note: note };
      ["readiness", "playbook", "versions", "version", "last_test_status", "last_test_at", "last_test_summary", "default_severity"].forEach((k) => delete body[k]);
      if (capability) delete body.id;
      return capability ? api.put<Capability>(`/api/capabilities/${capability.id}`, body) : api.post<Capability>("/api/capabilities", body);
    },
    { invalidate: [["capabilities"], ["capability"], ["capability-usage"]], success: (c: any) => (c.governed ? c.message : `${c.id} saved (v${c.version})`),
      onSuccess: (c: any) => { onOpenChange(false); if (!c.governed) onSaved?.(c); } },
  );

  const set = (k: keyof Capability) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  const primary = (f.analytics_type ?? "descriptive") as AnalyticsType;
  const supporting = (f.analytics_perspectives ?? [primary]).filter((t) => t !== primary);
  const setPrimary = (t: AnalyticsType) => setF({ ...f, analytics_type: t, analytics_perspectives: [t, ...supporting.filter((x) => x !== t)] });
  const toggleSupporting = (t: AnalyticsType) =>
    setF({ ...f, analytics_perspectives: [primary, ...(supporting.includes(t) ? supporting.filter((x) => x !== t) : [...supporting, t])] });
  const list = (k: keyof Capability, ph?: string) => <ListInput value={(f[k] as string[]) ?? []} onChange={(v) => setF({ ...f, [k]: v })} placeholder={ph} />;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>{capability ? `Edit ${capability.id} · ${capability.name}` : "New analytical capability"}</DialogTitle>
          <DialogDescription>Capabilities are governed, reusable analyses. Changes to a published capability are saved as a draft revision that must be validated, approved and published before agents use it.</DialogDescription>
        </DialogHeader>
        <div className="grid max-h-[65vh] gap-3 overflow-y-auto pr-1 sm:grid-cols-2">
          <Field label="Name"><Input value={f.name ?? ""} onChange={set("name")} /></Field>
          <div className="grid grid-cols-3 gap-3">
            <Field label="Domain">
              <NativeSelect value={f.domain} onChange={set("domain")} disabled={!!capability}>
                {(domains.data ?? []).map((d) => <option key={d.key} value={d.key}>{d.name}</option>)}
              </NativeSelect>
            </Field>
            <Field label="Status">
              <NativeSelect value={f.status} onChange={set("status")}>
                <option value="draft">draft</option><option value="active">active</option><option value="inactive">inactive</option>
              </NativeSelect>
            </Field>
            <Field label="Priority"><Input type="number" min={0} max={100} value={f.priority ?? 50} onChange={(e) => setF({ ...f, priority: Number(e.target.value) })} /></Field>
          </div>
          <Field label="Analytical type" hint={PERSPECTIVES[primary].question}>
            <NativeSelect aria-label="Analytical type" value={primary} onChange={(e) => setPrimary(e.target.value as AnalyticsType)}>
              {ANALYTICS_TYPES.map((t) => <option key={t} value={t}>{PERSPECTIVES[t].label}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Also supports" hint="Secondary perspectives this capability informs">
            <div className="flex flex-wrap gap-3 pt-1.5 text-[13px]">
              {ANALYTICS_TYPES.filter((t) => t !== primary).map((t) => (
                <label key={t} className="inline-flex items-center gap-1.5">
                  <input type="checkbox" checked={supporting.includes(t)} onChange={() => toggleSupporting(t)} /> {PERSPECTIVES[t].label}
                </label>
              ))}
            </div>
          </Field>
          <Field label="Description" className="sm:col-span-2"><Textarea rows={2} value={f.description ?? ""} onChange={set("description")} /></Field>
          <Field label="Business objective" className="sm:col-span-2"><Textarea rows={2} value={f.business_objective ?? ""} onChange={set("business_objective")} /></Field>
          <Field label="Required entities" hint={`Known: ${(entities.data ?? []).map((e) => e.key).slice(0, 8).join(", ")}…`}>{list("required_entities")}</Field>
          <Field label="Required relationships" hint={`${rels.data?.length ?? 0} defined; use keys like application.has_vulnerability.vulnerability`}>{list("required_relationships")}</Field>
          <Field label="Required attributes">{list("required_attributes")}</Field>
          <Field label="Dimensions">{list("dimensions", "team, business_unit")}</Field>
          <Field label="Methodology" className="sm:col-span-2"><Textarea rows={2} value={f.methodology ?? ""} onChange={set("methodology")} /></Field>
          <Field label="Detection criteria" className="sm:col-span-2" hint="Plain-language rule; the executable criteria live in parameters.criteria">
            <Textarea rows={2} value={f.detection_criteria ?? ""} onChange={set("detection_criteria")} />
          </Field>
          <Field label="Playbook">
            <NativeSelect value={f.playbook_key ?? ""} onChange={(e) => setF({ ...f, playbook_key: e.target.value || null })}>
              <option value="">— none —</option>
              {(playbooks.data ?? []).map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Time windows (days)">
            <ListInput value={(f.time_windows ?? []).map(String)} onChange={(v) => setF({ ...f, time_windows: v.map(Number).filter((n) => !Number.isNaN(n)) })} />
          </Field>
          <Field label="Business questions">{list("business_questions")}</Field>
          <Field label="Limitations">{list("limitations")}</Field>
          <Field label="Confidence requirements" className="sm:col-span-2"
                 hint={primary === "predictive" ? "A predictive capability must state its backtest and the error it must stay under" : undefined}>
            {list("confidence_requirements")}
          </Field>
          <Field label="Keywords" hint="Used by the agent to select this capability">{list("keywords")}</Field>
          <Field label="Example questions">{list("example_questions")}</Field>
          <Field label="Recommended actions" className="sm:col-span-2">{list("recommended_actions")}</Field>
          <Field label="Parameters (JSON)" className="sm:col-span-2" hint="SQL, criteria, thresholds, templates and metrics consumed by the playbook steps">
            <Textarea
              rows={12}
              className="font-mono text-[11.5px]"
              value={params}
              onChange={(e) => {
                setParams(e.target.value);
                try { JSON.parse(e.target.value); setParamErr(null); } catch (err: any) { setParamErr(err.message); }
              }}
            />
            {paramErr && <p className="text-xs text-red-700">{paramErr}</p>}
          </Field>
          <Field label="Change note" className="sm:col-span-2"><Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What changed and why" /></Field>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={save.isPending || !!paramErr || !f.name} onClick={() => save.mutate(undefined)}>{capability ? "Save new version" : "Create capability"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
