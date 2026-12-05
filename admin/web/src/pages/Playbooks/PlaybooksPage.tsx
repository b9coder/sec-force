import * as React from "react";
import { useNavigate } from "react-router-dom";
import { Plus, Workflow } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation, useDomains, usePlaybooks } from "@shared/hooks/queries";
import type { Playbook } from "@shared/types";
import { Badge, Button, Card, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect, Textarea } from "@shared/components/ui";
import { DomainBadge, PageBody, PageHeader, QueryState } from "@shared/components/common";

export default function PlaybooksPage() {
  const pbs = usePlaybooks();
  const nav = useNavigate();
  const [open, setOpen] = React.useState(false);
  return (
    <>
      <PageHeader
        icon={<Workflow className="size-4" />}
        title="Playbooks"
        description="Reusable, typed analysis procedures. Capabilities run playbooks with their own parameters; each step is a relationship, SQL, Python, statistics, condition, validation, LLM or output step."
        actions={<Button onClick={() => setOpen(true)}><Plus /> New playbook</Button>}
      />
      <PageBody>
        <QueryState q={pbs}>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {(pbs.data ?? []).map((p) => (
              <Card key={p.key} className="cursor-pointer p-4 transition-colors hover:border-blue-300" onClick={() => nav(`/admin/playbooks/${p.key}`)}>
                <div className="flex items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="font-semibold text-slate-800">{p.name}</div>
                    <div className="font-mono text-[11px] text-muted-foreground">{p.key} · v{p.version}</div>
                  </div>
                  {p.is_template && <Badge variant="blue">template</Badge>}
                  {p.domain === "shared" ? <Badge variant="outline">shared</Badge> : <DomainBadge domain={p.domain} />}
                </div>
                <p className="mt-2 line-clamp-2 text-xs text-slate-600">{p.description}</p>
                <div className="mt-3 flex flex-wrap gap-1">
                  {Object.entries(p.steps.reduce<Record<string, number>>((a, s) => ((a[s.type] = (a[s.type] ?? 0) + 1), a), {})).map(([t, n]) => (
                    <Badge key={t} variant="secondary">{n} {t}</Badge>
                  ))}
                </div>
                <div className="mt-2 text-[11px] text-muted-foreground">
                  {p.used_by?.length ? `Used by ${p.used_by.length} capabilit${p.used_by.length === 1 ? "y" : "ies"}: ${p.used_by.slice(0, 4).map((u) => u.id).join(", ")}${p.used_by.length > 4 ? "…" : ""}` : "Not used by any capability"}
                </div>
              </Card>
            ))}
          </div>
        </QueryState>
      </PageBody>
      <NewPlaybookDialog open={open} onOpenChange={setOpen} templates={(pbs.data ?? []).filter((p) => p.is_template)} onCreated={(p) => nav(`/admin/playbooks/${p.key}`)} />
    </>
  );
}

function NewPlaybookDialog({ open, onOpenChange, templates, onCreated }: { open: boolean; onOpenChange: (v: boolean) => void; templates: Playbook[]; onCreated: (p: Playbook) => void }) {
  const domains = useDomains();
  const [name, setName] = React.useState("");
  const [domain, setDomain] = React.useState("shared");
  const [desc, setDesc] = React.useState("");
  const [from, setFrom] = React.useState("");
  const create = useApiMutation(
    () => {
      const t = templates.find((x) => x.key === from);
      return api.post<Playbook>("/api/playbooks", { name, domain, description: desc, instructions: t?.instructions ?? "", steps: t?.steps ?? [], parameters: t?.parameters ?? {}, is_template: false });
    },
    { invalidate: [["playbooks"]], success: "Playbook created", onSuccess: (p) => { onOpenChange(false); onCreated(p); } },
  );
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New playbook</DialogTitle>
          <DialogDescription>Start empty or copy the steps of a template.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Exception hygiene review" /></Field>
          <Field label="Domain">
            <NativeSelect value={domain} onChange={(e) => setDomain(e.target.value)}>
              <option value="shared">Shared (all domains)</option>
              {(domains.data ?? []).map((d) => <option key={d.key} value={d.key}>{d.name}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Start from">
            <NativeSelect value={from} onChange={(e) => setFrom(e.target.value)}>
              <option value="">Empty playbook</option>
              {templates.map((t) => <option key={t.key} value={t.key}>Template: {t.name}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Description"><Textarea rows={2} value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={!name || create.isPending} onClick={() => create.mutate(undefined)}>Create</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
