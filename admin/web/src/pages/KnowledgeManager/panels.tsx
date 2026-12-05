/* The AI Knowledge Manager's right-hand panels: Change Plan, Knowledge Preview, Validation and Governance. */
import * as React from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, CircleDashed, ExternalLink, History, Info, RotateCcw, XCircle } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { Badge, Button, Field, Input, Textarea } from "@shared/components/ui";
import { StatusBadge } from "@shared/components/common";
import { cn, timeAgo } from "@shared/lib/utils";
import {
  ACTION_LABEL, ACTION_TONE, COMPONENT_LABEL, DIMENSION_LABEL, KM, type KmChangeSet, type KmFinding, type KmItem, type KmMeta, findingsOf, provenanceKind, recordHref,
} from "./model";

function ActionBadge({ action }: { action: string }) {
  return <span className={cn("inline-flex rounded border px-1.5 py-0.5 text-[10.5px] font-medium", ACTION_TONE[action] ?? ACTION_TONE.reuse)}>{ACTION_LABEL[action] ?? action}</span>;
}

function ItemStatus({ item }: { item: KmItem }) {
  const s = item.validation?.summary;
  if (item.status === "failed" || item.status === "invalid" || (s && s.errors > 0)) return <XCircle className="size-4 text-red-600" aria-label="blocking issues" />;
  if (s && s.warnings > 0) return <AlertTriangle className="size-4 text-amber-500" aria-label="warnings" />;
  if (item.validation?.at) return <CheckCircle2 className="size-4 text-emerald-600" aria-label="valid" />;
  return <CircleDashed className="size-4 text-slate-400" aria-label="not validated" />;
}

/* ------------------------------------------------------------------ Change plan: dependency graph and items */
function DependencyGraph({ cs, onSelect }: { cs: KmChangeSet; onSelect: (id: number) => void }) {
  const { nodes, edges, order } = cs.graph;
  if (!nodes.length) return null;
  // layer = longest chain of dependencies inside the change set, so arrows always point right
  const depth: Record<string, number> = {};
  for (const k of order) depth[k] = Math.max(0, ...edges.filter((e) => e.to === k).map((e) => (depth[e.from] ?? 0) + 1));
  const layers: string[][] = [];
  for (const k of order) (layers[depth[k] ?? 0] ??= []).push(k);
  const W = 132, H = 34, GX = 34, GY = 10;
  const pos: Record<string, { x: number; y: number }> = {};
  layers.forEach((col, ci) => col.forEach((k, ri) => { pos[k] = { x: ci * (W + GX), y: ri * (H + GY) }; }));
  const width = layers.length * (W + GX) - GX, height = Math.max(...layers.map((c) => c.length)) * (H + GY) - GY;
  const byKey = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const fill: Record<string, string> = { create: "#ecfdf5", update: "#eff6ff", retire: "#fffbeb" };
  const stroke: Record<string, string> = { create: "#10b981", update: "#3b82f6", retire: "#f59e0b" };
  return (
    <div className="overflow-x-auto rounded-md border bg-slate-50 p-2" data-testid="dependency-graph">
      <svg width={width} height={height} role="img" aria-label="Dependency graph">
        <defs><marker id="km-arrow" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0,0 L7,3.5 L0,7 z" fill="#94a3b8" /></marker></defs>
        {edges.filter((e) => pos[e.from] && pos[e.to]).map((e, i) => (
          <line key={i} x1={pos[e.from].x + W} y1={pos[e.from].y + H / 2} x2={pos[e.to].x - 2} y2={pos[e.to].y + H / 2} stroke="#94a3b8" strokeWidth={1.2} markerEnd="url(#km-arrow)" />
        ))}
        {order.map((k) => {
          const n = byKey[k];
          if (!n || !pos[k]) return null;
          return (
            <g key={k} transform={`translate(${pos[k].x},${pos[k].y})`} className="cursor-pointer" onClick={() => onSelect(n.item_id)}>
              <title>{`${n.label} (${n.kind}, ${n.action}, ${n.status})`}</title>
              <rect width={W} height={H} rx={6} fill={fill[n.action] ?? "#fff"} stroke={stroke[n.action] ?? "#cbd5e1"} strokeDasharray={n.action === "reuse" || n.action === "verify" ? "3 2" : undefined} />
              <text x={8} y={14} fontSize={10.5} fill="#0f172a" fontWeight={600}>{n.label.length > 20 ? `${n.label.slice(0, 19)}…` : n.label}</text>
              <text x={8} y={27} fontSize={9.5} fill="#64748b">{`${ACTION_LABEL[n.action] ?? n.action} · ${n.kind.replace(/_/g, " ")}`.slice(0, 26)}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function ChangePlanPanel({ cs, onSelect }: { cs: KmChangeSet; onSelect: (id: number) => void }) {
  const changing = cs.items.filter((i) => ["create", "update", "retire"].includes(i.action));
  const done = cs.items.filter((i) => ["published", "reused", "verified"].includes(i.status)).length;
  const rank = Object.fromEntries(cs.graph.order.map((k, i) => [k, i]));
  const items = [...cs.items].sort((a, b) => (rank[a.target_key] ?? 99) - (rank[b.target_key] ?? 99));
  return (
    <div className="space-y-3" data-testid="change-plan">
      <div>
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-900">{cs.title}</h3>
          <StatusBadge status={cs.status} />
        </div>
        <p className="text-xs text-slate-500">{cs.id} · {changing.length} change(s), {cs.items.length - changing.length} reused or validated · {done}/{cs.items.length} complete</p>
        <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100"><div className="h-full bg-violet-500" style={{ width: `${(100 * done) / Math.max(1, cs.items.length)}%` }} /></div>
      </div>
      <DependencyGraph cs={cs} onSelect={onSelect} />
      <ol className="space-y-1.5">
        {items.map((i, n) => (
          <li key={i.id}>
            <button className="w-full rounded-md border bg-white p-2 text-left hover:border-violet-300" onClick={() => onSelect(i.id)}>
              <div className="flex items-center gap-2">
                <span className="w-4 text-right font-mono text-[11px] text-slate-400">{n + 1}</span>
                <ActionBadge action={i.action} />
                <span className="min-w-0 flex-1 truncate text-[13px] font-medium text-slate-800">{i.proposed?.name || i.title || i.target_key}</span>
                <ItemStatus item={i} />
              </div>
              <div className="mt-1 pl-6 text-[11.5px] text-slate-600">
                <span className="text-slate-500">{COMPONENT_LABEL[i.component] ?? i.component} · {i.kind_label} · </span><code>{i.target_key}</code>
                <p className="mt-0.5">{i.reason}</p>
                {i.depends_on.length > 0 && <p className="mt-0.5 text-slate-500">Depends on: {i.depends_on.join(", ")}</p>}
                {i.error && <p className="mt-0.5 text-red-600">{i.error}</p>}
              </div>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

/* ------------------------------------------------------------------ Knowledge preview: structured, editable, with provenance */
const PROV_TONE = { user: "bg-blue-50 text-blue-700 ring-blue-200", existing: "bg-slate-100 text-slate-700 ring-slate-200", agent: "bg-violet-50 text-violet-700 ring-violet-200", unknown: "bg-white text-slate-500 ring-slate-200" };
const PROV_LABEL = { user: "from you", existing: "existing approved record", agent: "agent recommendation", unknown: "" };

export function PreviewPanel({ cs, itemId, onSelect, onChanged, canEdit }: { cs: KmChangeSet; itemId: number | null; onSelect: (id: number) => void; onChanged: () => void; canEdit: boolean }) {
  const item = cs.items.find((i) => i.id === itemId) ?? cs.items[0];
  const [name, setName] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [spec, setSpec] = React.useState("");
  const [specError, setSpecError] = React.useState<string | null>(null);
  React.useEffect(() => {
    setName(item?.proposed?.name ?? "");
    setDescription(item?.proposed?.description ?? "");
    setSpec(JSON.stringify(item?.proposed?.spec ?? {}, null, 2));
    setSpecError(null);
  }, [item?.id, item?.proposed]);
  const save = useApiMutation(() => {
    let parsed: Record<string, unknown>;
    try { parsed = JSON.parse(spec); } catch (e) { setSpecError(String(e)); return Promise.reject(new Error("The specification is not valid JSON")); }
    return api.put<KmChangeSet>(`${KM}/change-sets/${cs.id}/items/${item!.id}`, { name, description, spec: parsed });
  }, { success: "Saved and revalidated", onSuccess: onChanged });
  if (!item) return null;
  const editable = canEdit && ["create", "update"].includes(item.action) && ["proposed", "drafted", "valid", "invalid", "rejected"].includes(cs.status);
  const dirty = name !== (item.proposed?.name ?? "") || description !== (item.proposed?.description ?? "") || spec !== JSON.stringify(item.proposed?.spec ?? {}, null, 2);
  return (
    <div className="space-y-3" data-testid="knowledge-preview">
      <select className="w-full rounded-md border bg-white px-2 py-1 text-sm" value={item.id} onChange={(e) => onSelect(Number(e.target.value))} aria-label="Record">
        {cs.items.map((i) => <option key={i.id} value={i.id}>{ACTION_LABEL[i.action]}: {i.proposed?.name || i.title || i.target_key}</option>)}
      </select>
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-600">
        <ActionBadge action={item.action} /> <span>{COMPONENT_LABEL[item.component]}</span> · <span>{item.kind_label}</span> · <code>{item.target_key}</code>
        {item.artifact_version && <Badge variant="outline">draft v{item.artifact_version}</Badge>}
        {item.base_version && <Badge variant="outline">based on v{item.base_version}</Badge>}
        <Link className="inline-flex items-center gap-0.5 text-violet-700 hover:underline" to={recordHref(item.registry_kind ?? item.target_kind, item.target_key)}>open in registry <ExternalLink className="size-3" /></Link>
      </div>
      <p className="rounded-md bg-slate-50 px-2 py-1.5 text-xs text-slate-600"><b>Why:</b> {item.reason}</p>
      {["create", "update"].includes(item.action) ? (
        <>
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} disabled={!editable} /></Field>
          <Field label="Description"><Textarea rows={3} value={description} onChange={(e) => setDescription(e.target.value)} disabled={!editable} /></Field>
          <Field label="Specification (follows the registry's schema for this kind)">
            <Textarea rows={14} className="font-mono text-[11.5px]" value={spec} onChange={(e) => { setSpec(e.target.value); setSpecError(null); }} disabled={!editable} aria-label="Specification" />
          </Field>
          {specError && <p className="text-xs text-red-600">{specError}</p>}
          {editable && <div className="flex justify-end"><Button size="sm" onClick={() => save.mutate(undefined)} disabled={!dirty || save.isPending}>Save and revalidate</Button></div>}
          {Object.keys(item.provenance ?? {}).length > 0 && (
            <div>
              <div className="mb-1 text-xs font-semibold text-slate-700">Where each value comes from</div>
              <div className="flex flex-wrap gap-1">
                {Object.entries(item.provenance).map(([k, v]) => {
                  const p = provenanceKind(v);
                  return <span key={k} title={v} className={cn("rounded px-1.5 py-0.5 text-[10.5px] ring-1", PROV_TONE[p])}>{k}: {PROV_LABEL[p] || v}</span>;
                })}
              </div>
            </div>
          )}
        </>
      ) : (
        <p className="text-xs text-slate-600">This record already exists and is {item.action === "reuse" ? "reused as it is" : "checked, not changed"}.</p>
      )}
      {item.existing && (
        <details className="rounded-md border bg-white p-2 text-xs" open={item.action !== "create"}>
          <summary className="cursor-pointer font-semibold text-slate-700">Existing record: {item.existing.name} ({item.existing.status}{item.existing.published_version ? `, published v${item.existing.published_version}` : ""})</summary>
          {item.existing.description && <p className="mt-1 text-slate-600">{item.existing.description}</p>}
          {item.existing.spec && <pre className="mt-1 max-h-56 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(item.existing.spec, null, 2)}</pre>}
        </details>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Validation: findings by dimension, with guidance */
const SEV_ICON = { error: <XCircle className="size-3.5 shrink-0 text-red-600" />, warning: <AlertTriangle className="size-3.5 shrink-0 text-amber-500" />, info: <Info className="size-3.5 shrink-0 text-slate-400" /> };

export function ValidationPanel({ cs, onSend, onSelect }: { cs: KmChangeSet; onSend: (t: string) => void; onSelect: (id: number) => void }) {
  const [showInfo, setShowInfo] = React.useState(false);
  const all = findingsOf(cs);
  const shown = all.filter((f) => showInfo || f.severity !== "info");
  const dims = Object.keys(DIMENSION_LABEL);
  const itemByKey = Object.fromEntries(cs.items.map((i) => [i.target_key, i]));
  const count = (d: string, s: string) => all.filter((f) => f.dimension === d && f.severity === s).length;
  return (
    <div className="space-y-3" data-testid="validation-panel">
      <div className="grid grid-cols-5 gap-1 text-center text-[10.5px]">
        {dims.map((d) => (
          <div key={d} className={cn("rounded-md border px-1 py-1.5", count(d, "error") ? "border-red-200 bg-red-50" : count(d, "warning") ? "border-amber-200 bg-amber-50" : "bg-emerald-50/50")}>
            <div className="font-medium text-slate-700">{DIMENSION_LABEL[d]}</div>
            <div className="text-slate-500">{count(d, "error")} blocking · {count(d, "warning")} warn</div>
          </div>
        ))}
      </div>
      <label className="flex items-center gap-1.5 text-xs text-slate-600"><input type="checkbox" checked={showInfo} onChange={(e) => setShowInfo(e.target.checked)} /> Show passed checks and notes</label>
      {shown.length === 0 && <p className="py-4 text-center text-sm text-emerald-700">No blocking issues or warnings.</p>}
      {dims.map((d) => {
        const fs = shown.filter((f) => f.dimension === d);
        if (!fs.length) return null;
        return (
          <div key={d}>
            <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{DIMENSION_LABEL[d]}</h4>
            <ul className="space-y-1.5">{fs.map((f, i) => <FindingRow key={i} f={f} onSend={onSend} onSelect={() => itemByKey[f.item ?? ""] && onSelect(itemByKey[f.item ?? ""].id)} />)}</ul>
          </div>
        );
      })}
    </div>
  );
}

function FindingRow({ f, onSend, onSelect }: { f: KmFinding; onSend: (t: string) => void; onSelect: () => void }) {
  return (
    <li className={cn("rounded-md border p-2 text-xs", f.severity === "error" ? "border-red-200 bg-red-50/60" : f.severity === "warning" ? "border-amber-200 bg-amber-50/50" : "bg-white")}>
      <div className="flex items-start gap-1.5">
        {SEV_ICON[f.severity]}
        <div className="min-w-0 flex-1">
          <p className="text-slate-800">{f.message}</p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            <button className="hover:underline" onClick={onSelect}>{f.item}</button> · {f.code}{f.source && f.source !== "deterministic" ? ` · ${f.source}` : ""}
          </p>
          {f.guidance && <p className="mt-1 text-slate-700">{f.guidance}</p>}
          {(f.related ?? []).length > 0 && (
            <p className="mt-1 text-slate-600">Related: {(f.related ?? []).map((r, i) => (
              <Link key={i} className="mr-1.5 text-violet-700 hover:underline" to={recordHref(r.kind, r.key)}>{r.name || r.key}{r.status ? ` (${r.status})` : ""}</Link>
            ))}</p>
          )}
          {(f.options ?? []).length > 0 && (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {(f.options ?? []).map((o) => <Button key={o.label} size="sm" variant="outline" className="h-6 px-2 text-[11px]" onClick={() => onSend(o.label)}>{o.label}</Button>)}
            </div>
          )}
        </div>
      </div>
    </li>
  );
}

/* ------------------------------------------------------------------ Governance: lifecycle, attribution, versions, human actions */
const FLOW = ["proposed", "drafted", "valid", "submitted", "approved", "published"];

function VersionHistory({ item, canRestore, onChanged }: { item: KmItem; canRestore: boolean; onChanged: () => void }) {
  const kind = item.target_kind.replace(/_revision$/, "");
  const q = useQuery({ queryKey: ["km", "record", kind, item.target_key], queryFn: () => api.get<any>(`${KM}/records/${kind}/${encodeURIComponent(item.target_key)}`) });
  const restore = useApiMutation((version: number) => api.post(`${KM}/records/restore`, { kind: item.registry_kind ?? kind, key: item.target_key, version }),
    { success: (r: any) => `Restored v${r?.version ?? ""}`, onSuccess: () => { q.refetch(); onChanged(); } });
  const versions: any[] = q.data?.history?.versions ?? [];
  if (q.isLoading) return <p className="text-[11px] text-slate-500">Loading versions…</p>;
  if (!versions.length) return <p className="text-[11px] text-slate-500">No registry versions yet{item.target_kind.startsWith("ontology") ? " (ontology changes apply directly when the change set is published)" : ""}.</p>;
  return (
    <ul className="space-y-0.5 text-[11px]">
      {versions.map((v) => (
        <li key={v.version} className="flex items-center gap-1.5">
          <span className="w-7 font-mono">v{v.version}</span><StatusBadge status={v.status} />
          <span className="min-w-0 flex-1 truncate text-slate-500">{v.created_by}{v.approved_by ? `, approved by ${v.approved_by}` : ""}{v.updated_at ? ` · ${timeAgo(v.updated_at)}` : ""}</span>
          {canRestore && ["superseded", "inactive", "retired"].includes(v.status) && (
            <Button size="sm" variant="ghost" className="h-5 px-1.5 text-[10.5px]" onClick={() => restore.mutate(v.version)} title="Roll back to this version"><RotateCcw className="mr-0.5 size-3" /> Restore</Button>
          )}
        </li>
      ))}
    </ul>
  );
}

export function GovernancePanel({ cs, onChanged, actor }: { cs: KmChangeSet; onChanged: () => void; actor?: KmMeta["actor"] }) {
  const [note, setNote] = React.useState("");
  const [open, setOpen] = React.useState<number | null>(null);
  const useAct = (path: string, label: string, body?: unknown) =>
    useApiMutation(() => api.post<KmChangeSet>(`${KM}/change-sets/${cs.id}/${path}`, body ?? {}), { success: label, onSuccess: () => { setNote(""); onChanged(); } });
  const validate = useAct("validate", "Revalidated");
  const draft = useAct("draft", "Drafts written and validated");
  const submit = useAct("submit", "Submitted for approval");
  const approve = useAct("approve", "Approved", { note });
  const reject = useAct("reject", "Sent back to the author", { note });
  const publish = useAct("publish", "Published");
  const discard = useAct("discard", "Change set discarded");
  const canAuthor = !!actor?.can_author, canApprove = !!actor?.can_approve;
  const editable = ["proposed", "drafted", "valid", "invalid", "rejected"].includes(cs.status);
  const step = FLOW.indexOf(cs.status === "invalid" ? "drafted" : cs.status === "partially_published" ? "published" : cs.status);
  const ownChange = actor && [cs.created_by, cs.submitted_by].includes(actor.user);
  return (
    <div className="space-y-3" data-testid="governance-panel">
      <ol className="flex items-center gap-1 text-[10.5px]">
        {FLOW.map((s, i) => (
          <li key={s} className={cn("flex-1 rounded px-1 py-1 text-center", i <= step && step >= 0 ? "bg-violet-600 text-white" : "bg-slate-100 text-slate-500")}>{s}</li>
        ))}
      </ol>
      <p className="text-xs text-slate-600">Status: <StatusBadge status={cs.status} />{cs.status === "partially_published" && <span className="ml-1 text-amber-700">Some items failed; see the change plan.</span>}</p>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
        <dt className="text-slate-500">Proposed by</dt><dd>{cs.created_by} (with the Knowledge Manager)</dd>
        <dt className="text-slate-500">Submitted by</dt><dd>{cs.submitted_by ?? "–"}</dd>
        <dt className="text-slate-500">Approved by</dt><dd>{cs.approved_by ?? "–"}</dd>
        <dt className="text-slate-500">Published by</dt><dd>{cs.published_by ?? "–"}</dd>
      </dl>

      <div className="space-y-2 rounded-md border bg-slate-50 p-2">
        <div className="text-xs font-semibold text-slate-700">Actions</div>
        <div className="flex flex-wrap gap-1.5">
          {canAuthor && editable && <Button size="sm" variant="outline" onClick={() => validate.mutate(undefined)} disabled={validate.isPending}>Revalidate</Button>}
          {canAuthor && cs.status === "proposed" && <Button size="sm" variant="outline" onClick={() => draft.mutate(undefined)} disabled={draft.isPending}>Create drafts</Button>}
          {canAuthor && editable && <Button size="sm" onClick={() => submit.mutate(undefined)} disabled={submit.isPending || cs.validation?.ok === false}>Submit for approval</Button>}
          {canApprove && cs.status === "submitted" && <Button size="sm" onClick={() => approve.mutate(undefined)} disabled={approve.isPending}>Approve</Button>}
          {canApprove && ["submitted", "approved"].includes(cs.status) && <Button size="sm" variant="outline" onClick={() => reject.mutate(undefined)} disabled={reject.isPending}>Reject</Button>}
          {canApprove && cs.status === "approved" && <Button size="sm" onClick={() => publish.mutate(undefined)} disabled={publish.isPending}>Publish</Button>}
          {canAuthor && !["published", "partially_published", "discarded"].includes(cs.status) && <Button size="sm" variant="ghost" onClick={() => discard.mutate(undefined)} disabled={discard.isPending}>Discard</Button>}
        </div>
        {canApprove && ["submitted", "approved"].includes(cs.status) && (
          <Input className="h-7 text-xs" placeholder="Approval or rejection note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
        )}
        {cs.status === "submitted" && canApprove && ownChange && <p className="text-[11px] text-amber-700">Four-eyes rule: if it is enforced, someone other than the author must approve.</p>}
        {!canApprove && ["submitted", "approved"].includes(cs.status) && <p className="text-[11px] text-slate-500">Waiting for an approver. The Knowledge Manager cannot approve or publish.</p>}
        {cs.validation?.ok === false && editable && <p className="text-[11px] text-red-600">Resolve the blocking validation issues before submitting.</p>}
      </div>

      <div>
        <div className="mb-1 text-xs font-semibold text-slate-700">Records and versions</div>
        <ul className="space-y-1">
          {cs.items.filter((i) => ["create", "update", "retire"].includes(i.action)).map((i) => (
            <li key={i.id} className="rounded-md border bg-white p-1.5 text-xs">
              <button className="flex w-full items-center gap-1.5 text-left" onClick={() => setOpen(open === i.id ? null : i.id)}>
                <History className="size-3.5 text-slate-400" /><span className="min-w-0 flex-1 truncate">{i.proposed?.name || i.target_key}</span>
                <StatusBadge status={i.status} />{i.artifact_version && <span className="font-mono text-[10.5px] text-slate-500">v{i.artifact_version}</span>}
              </button>
              {open === i.id && <div className="mt-1 border-t pt-1"><VersionHistory item={i} canRestore={canApprove} onChanged={onChanged} /></div>}
            </li>
          ))}
        </ul>
      </div>

      <div>
        <div className="mb-1 text-xs font-semibold text-slate-700">Change history</div>
        <ol className="space-y-0.5 text-[11px] text-slate-600">
          {[...cs.history].reverse().map((h, i) => (
            <li key={i}><span className="text-slate-400">{timeAgo(h.at)}</span> · <b>{h.actor}</b> ({h.role}) {h.action.replace(/_/g, " ")}: {h.from} → {h.to}{h.note ? ` · “${h.note}”` : ""}</li>
          ))}
        </ol>
      </div>
    </div>
  );
}
