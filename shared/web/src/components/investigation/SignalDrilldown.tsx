import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, ChevronDown, CircleDashed, CornerLeftUp, FileSearch, GitBranch, Link2, Loader2, RefreshCw, Search, ShieldCheck, Table2, X } from "lucide-react";
import { api } from "@shared/services/api";
import type { Drilldown, SignalBranch, SignalDetail, SignalRecords } from "@shared/types";
import { Badge, Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@shared/components/ui";
import { DataTable, KeyValue, SeverityBadge, SqlBlock } from "@shared/components/common";
import { cn } from "@shared/lib/utils";

const MODE_LABEL: Record<string, string> = {
  profile: "Profile against peers",
  compare: "Comparison",
  related: "Related entities",
  relation: "Link between signals",
  explain: "How it was detected",
  records: "Supporting records",
};

const REVALIDATION: Record<string, { label: string; variant: "green" | "amber" | "red" | "secondary" }> = {
  reproduced: { label: "Evidence reproduced", variant: "green" },
  changed: { label: "Evidence changed since detection", variant: "amber" },
  not_reproduced: { label: "Finding no longer reproduces", variant: "red" },
  unavailable: { label: "Could not re-check", variant: "red" },
  not_checked: { label: "Not re-checked", variant: "secondary" },
};

const LINK_LABEL: Record<string, string> = { child_of: "Found within", overlaps: "Overlaps with", associated_with: "Associated with" };

/** A follow-up about one signal: which signal and branch, the evidence check, the visible plan, the results and the records behind them. */
export function DrilldownPanel({
  drilldown,
  busy,
  onInvestigate,
}: {
  drilldown: Drilldown;
  busy?: boolean;
  /** continue the investigation of a given signal (a clarification option, the parent signal) */
  onInvestigate?: (signalId: string, title: string) => void;
}) {
  const d = drilldown;
  if (d.clarify) {
    return (
      <div data-testid="drilldown-clarify" className="rounded-lg border border-amber-200 bg-amber-50/50 p-3">
        <div className="mb-2 text-[12.5px] font-medium text-amber-900">Which signal do you mean?</div>
        <div className="space-y-1.5">
          {d.clarify.options.map((o) => (
            <button
              key={o.id}
              disabled={busy || !onInvestigate}
              onClick={() => onInvestigate?.(o.id, o.title)}
              className="flex w-full items-center gap-2 rounded-md border bg-white px-3 py-1.5 text-left text-[12.5px] text-slate-700 hover:border-blue-300 hover:bg-blue-50 disabled:opacity-60"
            >
              <Search className="size-3.5 shrink-0 text-blue-600" />
              {o.title}
            </button>
          ))}
        </div>
      </div>
    );
  }
  const s = d.signal;
  if (!s) return null;
  const rv = d.revalidation ? REVALIDATION[d.revalidation.status] ?? { label: d.revalidation.status, variant: "secondary" as const } : null;
  const tw = d.time_window;
  return (
    <div data-testid="drilldown" className="overflow-hidden rounded-lg border bg-white shadow-[var(--shadow-card)]">
      <div className="space-y-1.5 px-4 pt-3 pb-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant="blue">
            <GitBranch className="size-3" /> Signal investigation
          </Badge>
          {d.mode && <Badge variant="outline">{MODE_LABEL[d.mode] ?? d.mode}</Badge>}
          <SeverityBadge severity={s.severity} />
          {d.branch && (
            <span className="text-[11px] text-muted-foreground">
              {d.branch.new ? "New branch" : `Branch · turn ${d.branch.turns}`}
            </span>
          )}
          {rv && (
            <Badge variant={rv.variant} className="ml-auto" title={d.revalidation?.detail}>
              <ShieldCheck className="size-3" /> {rv.label}
            </Badge>
          )}
        </div>
        <div className="text-[13.5px] font-semibold text-slate-900">{s.title}</div>
        {s.parent && (
          <button
            className="flex items-center gap-1 text-[11.5px] text-blue-700 hover:underline disabled:text-slate-500"
            disabled={busy || !onInvestigate}
            onClick={() => onInvestigate?.(s.parent!.id, s.parent!.title)}
          >
            <CornerLeftUp className="size-3" /> Found while investigating “{s.parent.title}”
          </button>
        )}
        <div className="flex flex-wrap items-center gap-1 text-[11.5px] text-slate-600">
          <span className="font-medium text-slate-700">
            {s.entity_count} {s.entity_count === 1 ? s.entity_label : plural(s.entity_label)}
          </span>
          {s.entities.slice(0, 6).map((e) => (
            <span key={e.id} className="rounded border bg-slate-50 px-1.5 py-px">
              {e.name}
            </span>
          ))}
          {s.entities.length > 6 && <span className="text-slate-400">+{s.entities.length - 6} more</span>}
          {tw && (tw.start || tw.lookback_days) && (
            <span className="ml-2 text-muted-foreground">
              Window {tw.start ? `${tw.start} → ${tw.end}` : `${tw.lookback_days} days to ${tw.end}`}
            </span>
          )}
        </div>
        {(d.others ?? []).length > 0 && (
          <div className="text-[11.5px] text-slate-600">
            With: {(d.others ?? []).map((o) => `“${o.title}”`).join(", ")}
          </div>
        )}
      </div>

      {(d.plan ?? []).length > 0 && <PlanSteps plan={d.plan!} />}

      {(d.tables ?? []).map((t, i) => (
        <div key={i} className="border-t px-4 py-2.5">
          <div className="mb-1.5 flex items-center gap-2 text-[12px] font-medium text-slate-700">
            <Table2 className="size-3.5 text-slate-400" /> {t.title}
            {t.total !== undefined && t.total > t.rows.length && <span className="text-[11px] font-normal text-muted-foreground">({t.rows.length} of {t.total})</span>}
          </div>
          <DataTable columns={t.columns} rows={t.rows} maxRows={12} />
        </div>
      ))}

      {d.records && (
        <div className="border-t px-4 py-2.5">
          <RecordsInspector signalId={s.id} initial={d.records} />
        </div>
      )}

      {(d.links ?? []).length > 0 && (
        <div className="border-t px-4 py-2.5" data-testid="signal-links">
          <div className="mb-1 flex items-center gap-1.5 text-[12px] font-medium text-slate-700">
            <Link2 className="size-3.5 text-slate-400" /> Links between signals
          </div>
          <ul className="space-y-1 text-[12px] text-slate-600">
            {d.links!.map((l, i) => (
              <li key={i} className="flex gap-2">
                <Badge variant={l.kind === "associated_with" && l.strong ? "violet" : "secondary"} className="shrink-0">
                  {LINK_LABEL[l.kind] ?? l.kind}
                </Badge>
                <span>{l.basis?.statement}</span>
              </li>
            ))}
          </ul>
          <p className="mt-1 text-[11px] text-muted-foreground">Links record overlap and association in the data. They are not evidence that one signal causes another.</p>
        </div>
      )}

      <div className="flex items-center gap-2 border-t bg-slate-50/60 px-4 py-1.5">
        <EvidenceButton signalId={s.id} />
        {d.package_id && <span className="text-[11px] text-slate-400">Evidence package {d.package_id}</span>}
      </div>
    </div>
  );
}

function plural(label: string): string {
  return label.endsWith("s") ? label : label.endsWith("y") ? `${label.slice(0, -1)}ies` : `${label}s`;
}

function PlanSteps({ plan }: { plan: NonNullable<Drilldown["plan"]> }) {
  const [open, setOpen] = React.useState(false);
  const done = plan.filter((p) => p.status === "completed").length;
  return (
    <div className="border-t px-4 py-2" data-testid="drilldown-plan">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex items-center gap-1.5 text-[12px] font-medium text-slate-600 hover:text-slate-900">
        <ChevronDown className={cn("size-3.5 transition-transform", !open && "-rotate-90")} />
        Investigation plan
        <span className="font-normal text-muted-foreground">
          ({done} of {plan.length} steps completed)
        </span>
      </button>
      {open && (
        <ol className="mt-1.5 space-y-1">
          {plan.map((p) => (
            <li key={p.id} className="flex items-start gap-2 text-[12px]">
              {p.status === "completed" ? (
                <Check className="mt-0.5 size-3.5 shrink-0 text-green-600" />
              ) : p.status === "failed" ? (
                <X className="mt-0.5 size-3.5 shrink-0 text-red-600" />
              ) : (
                <CircleDashed className="mt-0.5 size-3.5 shrink-0 text-slate-400" />
              )}
              <Badge variant={p.kind === "python" ? "violet" : p.kind === "gap" ? "amber" : "outline"} className="shrink-0">
                {p.kind === "python" ? "sandbox" : p.kind}
              </Badge>
              <span className="text-slate-700">{p.title}</span>
              {p.detail && <span className="text-muted-foreground">· {p.detail}</span>}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/** The records behind a signal: the first page inline, every page in the inspector. Fetched through the governed records endpoint. */
export function RecordsInspector({ signalId, initial }: { signalId: string; initial?: SignalRecords | null }) {
  const [open, setOpen] = React.useState(false);
  const [page, setPage] = React.useState(1);
  const pageSize = 25;
  const q = useQuery({
    queryKey: ["signal-records", signalId, page],
    queryFn: () => api.get<SignalRecords>(`/api/signals/${signalId}/records?page=${page}&page_size=${pageSize}`),
    enabled: open,
  });
  const total = initial?.pagination?.total ?? initial?.rows.length ?? 0;
  const pages = Math.max(1, Math.ceil((q.data?.pagination?.total ?? total) / pageSize));
  return (
    <div data-testid="records-inspector">
      <div className="mb-1.5 flex items-center gap-2 text-[12px] font-medium text-slate-700">
        <Table2 className="size-3.5 text-slate-400" /> Supporting records
        <span className="font-normal text-muted-foreground">
          {total} · {initial?.source}
        </span>
        <Button size="sm" variant="outline" className="ml-auto h-6 text-[11.5px]" onClick={() => setOpen(true)}>
          <FileSearch className="size-3.5" /> Inspect all records
        </Button>
      </div>
      {initial && <DataTable columns={initial.columns} rows={initial.rows} maxRows={10} />}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent wide>
          <DialogHeader>
            <DialogTitle>Supporting records</DialogTitle>
            <DialogDescription>The records the finding rests on, read through governed data access. {q.data?.source ?? initial?.source}</DialogDescription>
          </DialogHeader>
          {q.isLoading ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" /> Loading
            </div>
          ) : q.error ? (
            <p className="text-xs text-red-700">{(q.error as Error).message}</p>
          ) : (
            <DataTable columns={q.data?.columns ?? []} rows={q.data?.rows ?? []} maxRows={pageSize} />
          )}
          <div className="mt-3 flex items-center gap-2 text-xs">
            <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </Button>
            <span className="text-muted-foreground">
              Page {page} of {pages} · {q.data?.pagination?.total ?? total} records
            </span>
            <Button size="sm" variant="outline" disabled={page >= pages} onClick={() => setPage(page + 1)}>
              Next
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** The signal's evidence package: detection, criteria, window, filters, provenance, versions and the queries, with a re-check. */
export function EvidenceButton({ signalId }: { signalId: string }) {
  const [open, setOpen] = React.useState(false);
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["signal", signalId], queryFn: () => api.get<SignalDetail>(`/api/signals/${signalId}`), enabled: open });
  const [checking, setChecking] = React.useState(false);
  const ev = q.data?.evidence;
  async function recheck() {
    setChecking(true);
    try {
      const r = await api.post<{ status: string; detail?: string }>(`/api/signals/${signalId}/revalidate`);
      toast.success(`${REVALIDATION[r.status]?.label ?? r.status}. ${r.detail ?? ""}`);
      qc.invalidateQueries({ queryKey: ["signal", signalId] });
    } catch (e: any) {
      toast.error(e.message);
    } finally {
      setChecking(false);
    }
  }
  const det = ev?.detection ?? {};
  const tw = ev?.time_window ?? {};
  const rv = ev?.revalidation;
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className="inline-flex items-center gap-1 text-[11.5px] font-medium text-slate-500 hover:text-slate-900">
        <ShieldCheck className="size-3.5" /> Evidence package
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent wide>
          <DialogHeader>
            <DialogTitle>Evidence package</DialogTitle>
            <DialogDescription>{q.data?.signal.title}</DialogDescription>
          </DialogHeader>
          {q.isLoading && <Loader2 className="size-4 animate-spin text-slate-400" />}
          {q.data && !ev && <p className="text-xs text-muted-foreground">No evidence package was recorded for this signal.</p>}
          {ev && (
            <div className="space-y-4 text-xs">
              <KeyValue
                items={[
                  ["Detection", det.capability_id ? `${det.capability_id}${det.capability_name ? ` · ${det.capability_name}` : ""}` : det.rule ?? det.type ?? "—"],
                  ["Criteria", det.criteria ?? "—"],
                  ["Window", tw.start ? `${tw.start} → ${tw.end}` : tw.lookback_days ? `${tw.lookback_days} days to ${tw.end}` : "—"],
                  ["Filters", Object.keys(ev.filters ?? {}).length ? JSON.stringify(ev.filters) : "None"],
                  ["Entities", `${(ev.entities ?? []).length} (${ev.entity_key})`],
                  ["Data sources", ((ev.provenance ?? {}).data_sources ?? []).join(", ") || "—"],
                  ["Completeness", ev.completeness != null ? `${Math.round(ev.completeness * 100)}%` : "—"],
                  ["Confidence", ev.confidence != null ? `${Math.round(ev.confidence * 100)}%` : "—"],
                  ["Fingerprint", <code key="fp" className="text-[11px]">{String(ev.fingerprint ?? "").slice(0, 16)}</code>],
                  [
                    "Last check",
                    rv ? (
                      <span key="rv">
                        <Badge variant={REVALIDATION[rv.status]?.variant ?? "secondary"}>{REVALIDATION[rv.status]?.label ?? rv.status}</Badge> {rv.detail}
                      </span>
                    ) : (
                      "Not re-checked yet"
                    ),
                  ],
                ]}
              />
              <Button size="sm" variant="outline" onClick={recheck} disabled={checking}>
                {checking ? <Loader2 className="animate-spin" /> : <RefreshCw />} Re-check against current data
              </Button>
              {Object.keys(ev.versions ?? {}).length > 0 && (
                <div>
                  <div className="mb-1 font-medium text-slate-700">Versions</div>
                  <pre className="max-h-40 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(ev.versions, null, 2)}</pre>
                </div>
              )}
              {(ev.statements?.facts ?? []).length > 0 && (
                <div>
                  <div className="mb-1 font-medium text-slate-700">Observed facts</div>
                  <ul className="list-disc space-y-0.5 pl-5 text-slate-600">
                    {ev.statements.facts.map((f: string, i: number) => (
                      <li key={i}>{f}</li>
                    ))}
                  </ul>
                </div>
              )}
              {(ev.queries ?? []).length > 0 && (
                <div className="space-y-2">
                  <div className="font-medium text-slate-700">Queries ({ev.queries.length})</div>
                  {ev.queries.slice(0, 8).map((x: any, i: number) => (
                    <SqlBlock key={i} sql={x.sql ?? ""} title={x.purpose} meta={x.rows != null ? <span>{x.rows} rows</span> : undefined} maxHeight={160} />
                  ))}
                </div>
              )}
              {(q.data?.children ?? []).length > 0 && (
                <div>
                  <div className="mb-1 font-medium text-slate-700">Signals found within it</div>
                  <ul className="list-disc space-y-0.5 pl-5 text-slate-600">
                    {q.data!.children.map((c) => (
                      <li key={c.id}>{c.title}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}

/** The conversation's investigation branches. Picking one sends the next question to that signal. */
export function BranchBar({
  branches,
  activeId,
  onSelect,
}: {
  branches: SignalBranch[];
  activeId: string | null;
  onSelect: (signalId: string | null) => void;
}) {
  if (!branches.length) return null;
  return (
    <div data-testid="branch-bar" className="mx-auto mb-2 flex max-w-4xl flex-wrap items-center gap-1.5 text-[12px]">
      <GitBranch className="size-3.5 text-slate-400" />
      <span className="text-slate-500">Investigations:</span>
      {branches.map((b) => (
        <button
          key={b.id}
          type="button"
          title={`${b.title}\n${b.turns} turn(s) · ${b.child_signals} new signal(s)${b.last_question ? `\nLast: ${b.last_question}` : ""}`}
          aria-pressed={activeId === b.signal_id}
          onClick={() => onSelect(activeId === b.signal_id ? null : b.signal_id)}
          className={cn(
            "max-w-[16rem] truncate rounded-full border px-2.5 py-0.5",
            activeId === b.signal_id ? "border-blue-600 bg-blue-600 text-white" : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50",
          )}
        >
          {b.title}
          <span className={cn("ml-1", activeId === b.signal_id ? "text-blue-100" : "text-slate-400")}>· {b.turns}</span>
        </button>
      ))}
      {activeId && <span className="text-slate-500">Next question goes to the selected signal.</span>}
    </div>
  );
}
