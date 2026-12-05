import * as React from "react";
import { useApiMutation, useCapabilities, useDomains } from "@shared/hooks/queries";
import { api } from "@shared/services/api";
import type { Job } from "@shared/types";
import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect, Switch, Textarea } from "@shared/components/ui";
import { ListInput } from "@shared/components/common";
import { cn } from "@shared/lib/utils";

const DOWS = [["mon", "Monday"], ["tue", "Tuesday"], ["wed", "Wednesday"], ["thu", "Thursday"], ["fri", "Friday"], ["sat", "Saturday"], ["sun", "Sunday"]];
const TZS = ["UTC", "America/New_York", "America/Chicago", "America/Los_Angeles", "Europe/London", "Europe/Berlin", "Asia/Kolkata", "Asia/Singapore", "Australia/Sydney"];

type JobDraft = Omit<Job, "id" | "schedule_description" | "next_run_at" | "last_run_at" | "last_status" | "last_run" | "runs">;
const BLANK: JobDraft = { name: "", description: "", domain: "vulnerability", capability_ids: [], scope: {}, lookback_days: 90, frequency: "weekly", schedule: { time: "08:00", day_of_week: "mon" }, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", recipients: [], output_format: "executive", enabled: true };

export function JobForm({ open, onOpenChange, job, onSaved }: { open: boolean; onOpenChange: (v: boolean) => void; job?: Job | null; onSaved?: (j: Job) => void }) {
  const domains = useDomains();
  const caps = useCapabilities();
  const [f, setF] = React.useState<JobDraft>(BLANK);
  React.useEffect(() => {
    if (!open) return;
    if (job) {
      const { id: _i, schedule_description: _s, next_run_at: _n, last_run_at: _l, last_status: _ls, last_run: _lr, runs: _r, ...rest } = job;
      setF(rest);
    } else setF({ ...BLANK });
  }, [open, job]);
  const domainCaps = (caps.data ?? []).filter((c) => c.domain === f.domain && c.status === "active");
  const tzs = TZS.includes(f.timezone) ? TZS : [f.timezone, ...TZS];

  const save = useApiMutation(() => (job ? api.put<Job>(`/api/jobs/${job.id}`, f) : api.post<Job>("/api/jobs", f)), {
    invalidate: [["jobs"], ["job"]],
    success: (j) => `Job saved. ${j.schedule_description}`,
    onSuccess: (j) => {
      onOpenChange(false);
      onSaved?.(j);
    },
  });
  const sch = f.schedule ?? {};
  const setSch = (p: Partial<Job["schedule"]>) => setF({ ...f, schedule: { ...sch, ...p } });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>{job ? `Edit job: ${job.name}` : "Schedule an intelligence job"}</DialogTitle>
          <DialogDescription>The job runs the LangGraph workflow over the chosen capabilities, stores the investigation and emails an HTML report to the recipients.</DialogDescription>
        </DialogHeader>
        <div className="grid max-h-[65vh] gap-3 overflow-y-auto pr-1 sm:grid-cols-2">
          <Field label="Job name" className="sm:col-span-2"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Weekly Vulnerability Intelligence Report" /></Field>
          <Field label="Description" className="sm:col-span-2"><Textarea rows={2} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
          <Field label="Domain">
            <NativeSelect value={f.domain} onChange={(e) => setF({ ...f, domain: e.target.value, capability_ids: [] })}>
              {(domains.data ?? []).map((d) => <option key={d.key} value={d.key}>{d.name}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Lookback (days)"><Input type="number" min={1} max={730} value={f.lookback_days} onChange={(e) => setF({ ...f, lookback_days: Number(e.target.value) })} /></Field>
          <Field label={`Capabilities (${f.capability_ids.length ? f.capability_ids.length + " selected" : "none selected = autonomous discovery"})`} className="sm:col-span-2">
            <div className="grid max-h-48 gap-1 overflow-y-auto rounded-md border bg-white p-2 sm:grid-cols-2">
              {domainCaps.map((c) => {
                const on = f.capability_ids.includes(c.id);
                return (
                  <label key={c.id} className={cn("flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-xs hover:bg-slate-50", on && "bg-blue-50")}>
                    <input type="checkbox" checked={on} onChange={() => setF({ ...f, capability_ids: on ? f.capability_ids.filter((x) => x !== c.id) : [...f.capability_ids, c.id] })} />
                    <span className="font-mono text-[10.5px] text-slate-500">{c.id}</span>
                    <span className="truncate">{c.name}</span>
                  </label>
                );
              })}
            </div>
          </Field>
          <Field label="Scope: entity IDs (optional)" hint="Restrict analysis to specific entities, e.g. APP004, APP006" className="sm:col-span-2">
            <ListInput value={f.scope?.entity_ids ?? []} onChange={(v) => setF({ ...f, scope: v.length ? { ...f.scope, entity_ids: v } : {} })} />
          </Field>
          <Field label="Frequency">
            <NativeSelect value={f.frequency} onChange={(e) => setF({ ...f, frequency: e.target.value as Job["frequency"] })}>
              {["once", "hourly", "daily", "weekly", "monthly"].map((x) => <option key={x}>{x}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Time zone">
            <NativeSelect value={f.timezone} onChange={(e) => setF({ ...f, timezone: e.target.value })}>
              {tzs.map((t) => <option key={t}>{t}</option>)}
            </NativeSelect>
          </Field>
          {f.frequency === "once" && <Field label="Run at (local to time zone)"><Input type="datetime-local" value={(sch.run_at ?? "").slice(0, 16)} onChange={(e) => setSch({ run_at: e.target.value })} /></Field>}
          {f.frequency === "hourly" && <Field label="Minute past the hour"><Input type="number" min={0} max={59} value={sch.minute ?? 0} onChange={(e) => setSch({ minute: Number(e.target.value) })} /></Field>}
          {["daily", "weekly", "monthly"].includes(f.frequency) && <Field label="Time"><Input type="time" value={sch.time ?? "08:00"} onChange={(e) => setSch({ time: e.target.value })} /></Field>}
          {f.frequency === "weekly" && (
            <Field label="Day of week">
              <NativeSelect value={sch.day_of_week ?? "mon"} onChange={(e) => setSch({ day_of_week: e.target.value })}>
                {DOWS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </NativeSelect>
            </Field>
          )}
          {f.frequency === "monthly" && <Field label="Day of month"><Input type="number" min={1} max={28} value={sch.day_of_month ?? 1} onChange={(e) => setSch({ day_of_month: Number(e.target.value) })} /></Field>}
          <Field label="Email recipients" hint="Comma-separated addresses" className="sm:col-span-2">
            <ListInput value={f.recipients} onChange={(v) => setF({ ...f, recipients: v })} placeholder="ciso@example.com, vm-team@example.com" />
          </Field>
          <Field label="Report format">
            <NativeSelect value={f.output_format} onChange={(e) => setF({ ...f, output_format: e.target.value })}>
              <option value="executive">Executive summary</option>
              <option value="detailed">Detailed (with evidence)</option>
            </NativeSelect>
          </Field>
          <Field label="Enabled">
            <div className="flex h-8 items-center gap-2 text-xs text-slate-600"><Switch checked={f.enabled} onCheckedChange={(v) => setF({ ...f, enabled: v })} /> {f.enabled ? "Runs on schedule" : "Paused"}</div>
          </Field>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={save.isPending || f.name.length < 3} onClick={() => save.mutate(undefined)}>{job ? "Save job" : "Create job"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
