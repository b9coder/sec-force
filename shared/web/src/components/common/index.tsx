import * as React from "react";
import { AlertTriangle, Check, Copy, Inbox, Loader2 } from "lucide-react";
import { useDomains } from "@shared/hooks/queries";
import { Badge, Button, Card, Skeleton, Table, TBody, TD, TH, THead, TR } from "@shared/components/ui";
import { cn, DOMAIN_FALLBACK_COLORS, formatCell, SEVERITY_COLORS } from "@shared/lib/utils";

export function PageHeader({ title, description, actions, icon }: { title: string; description?: React.ReactNode; actions?: React.ReactNode; icon?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 border-b bg-white px-6 py-4">
      <div className="flex items-start gap-3">
        {icon && <div className="mt-0.5 grid size-8 place-items-center rounded-md bg-blue-50 text-blue-700">{icon}</div>}
        <div>
          <h1 className="text-[17px] font-semibold text-slate-900">{title}</h1>
          {description && <p className="mt-0.5 max-w-3xl text-[13px] text-muted-foreground">{description}</p>}
        </div>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function PageBody({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("space-y-4 p-6", className)}>{children}</div>;
}

export function EmptyState({ title, description, action, icon }: { title: string; description?: React.ReactNode; action?: React.ReactNode; icon?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed bg-white px-6 py-10 text-center">
      <div className="text-slate-400">{icon ?? <Inbox className="size-7" />}</div>
      <div className="text-[13px] font-medium text-slate-700">{title}</div>
      {description && <div className="max-w-md text-xs text-muted-foreground">{description}</div>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const msg = (error as any)?.message ?? String(error);
  return (
    <div className="flex items-start gap-3 rounded-lg border border-red-200 bg-red-50 p-4 text-[13px] text-red-800">
      <AlertTriangle className="mt-0.5 size-4 shrink-0" />
      <div className="flex-1">
        <div className="font-medium">Something went wrong</div>
        <div className="mt-0.5 text-xs">{msg}</div>
      </div>
      {retry && (
        <Button size="sm" variant="outline" onClick={retry}>
          Retry
        </Button>
      )}
    </div>
  );
}

export function Loading({ rows = 3, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("space-y-2", className)}>
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-10 w-full" />
      ))}
    </div>
  );
}

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("size-4 animate-spin", className)} />;
}

export function QueryState({ q, children, rows }: { q: { isLoading: boolean; error: unknown; refetch?: () => void }; children: React.ReactNode; rows?: number }) {
  if (q.isLoading) return <Loading rows={rows} />;
  if (q.error) return <ErrorState error={q.error} retry={q.refetch} />;
  return <>{children}</>;
}

const SEV_VARIANT: Record<string, "red" | "orange" | "amber" | "green" | "secondary"> = { critical: "red", high: "orange", medium: "amber", low: "green" };
export function SeverityBadge({ severity, className }: { severity?: string | null; className?: string }) {
  if (!severity) return null;
  return (
    <Badge variant={SEV_VARIANT[severity] ?? "secondary"} className={cn("capitalize", className)}>
      <span className="size-1.5 rounded-full" style={{ background: SEVERITY_COLORS[severity] ?? "#64748b" }} />
      {severity}
    </Badge>
  );
}

const CLASS_VARIANT: Record<string, "blue" | "amber" | "violet"> = { confirmed: "blue", potential: "amber", hypothesis: "violet" };
export function ClassificationBadge({ value }: { value?: string | null }) {
  if (!value) return null;
  return (
    <Badge variant={CLASS_VARIANT[value] ?? "secondary"} className="capitalize">
      {value === "confirmed" ? "Confirmed signal" : value === "potential" ? "Potential signal" : "Hypothesis"}
    </Badge>
  );
}

const STATUS_VARIANT: Record<string, "green" | "red" | "amber" | "blue" | "secondary" | "violet"> = {
  ok: "green", succeeded: "green", completed: "green", active: "green", sent: "green", logged: "blue", success: "green",
  failed: "red", error: "red", running: "blue", queued: "blue", pending: "amber", awaiting_approval: "violet", draft: "amber",
  inactive: "secondary", archived: "secondary", stopped: "secondary", skipped: "secondary", completed_with_errors: "amber", no_signal: "secondary", blocked: "amber",
  published: "green", in_review: "violet", approved: "blue", superseded: "secondary", rejected: "red", cancelled: "secondary", open: "amber",
  accepted: "blue", resolved: "green", reviewed: "blue", actioned: "green", dismissed: "secondary", retired: "secondary",
};
export function StatusBadge({ status, className }: { status?: string | null; className?: string }) {
  if (!status) return <span className="text-xs text-muted-foreground">—</span>;
  return (
    <Badge variant={STATUS_VARIANT[status] ?? "secondary"} className={className}>
      {status === "running" && <Loader2 className="size-3 animate-spin" />}
      {status.replace(/_/g, " ")}
    </Badge>
  );
}

export function useDomainMap() {
  const { data } = useDomains();
  return React.useMemo(() => Object.fromEntries((data ?? []).map((d) => [d.key, d])), [data]);
}

export function domainColor(key: string, map: Record<string, { color?: string }>) {
  return map[key]?.color || DOMAIN_FALLBACK_COLORS[key] || "#64748b";
}

export function DomainBadge({ domain, className }: { domain?: string | null; className?: string }) {
  const map = useDomainMap();
  if (!domain) return null;
  const c = domainColor(domain, map);
  const name = map[domain]?.name ?? domain.replace(/_/g, " ");
  return (
    <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border bg-white px-1.5 py-0.5 text-[11px] font-medium text-slate-700", className)}>
      <span className="size-2 rounded-sm" style={{ background: c }} />
      {name}
    </span>
  );
}

export function ConfidenceMeter({ value, label, compact }: { value: number; label?: string; compact?: boolean }) {
  const pct = Math.round((value ?? 0) * 100);
  const color = pct >= 75 ? "#16a34a" : pct >= 50 ? "#ca8a04" : "#dc2626";
  return (
    <div className={cn("flex items-center gap-2", compact ? "text-[11px]" : "text-xs")}>
      <div className={cn("overflow-hidden rounded-full bg-slate-100", compact ? "h-1.5 w-12" : "h-2 w-20")}>
        <div className="h-full rounded-full" style={{ width: `${pct}%`, background: color }} />
      </div>
      <span className="tabular-nums text-slate-600">
        {pct}%{label ? ` · ${label}` : ""}
      </span>
    </div>
  );
}

export function CopyButton({ text, className }: { text: string; className?: string }) {
  const [ok, setOk] = React.useState(false);
  return (
    <button
      type="button"
      className={cn("rounded p-1 text-slate-400 hover:bg-white/10 hover:text-slate-200", className)}
      onClick={() => {
        navigator.clipboard?.writeText(text);
        setOk(true);
        setTimeout(() => setOk(false), 1200);
      }}
      aria-label="Copy"
    >
      {ok ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
    </button>
  );
}

export function SqlBlock({ sql, title, meta, maxHeight = 260 }: { sql: string; title?: string; meta?: React.ReactNode; maxHeight?: number }) {
  return (
    <div className="overflow-hidden rounded-md border border-slate-800 bg-[#0b1220]">
      {(title || meta) && (
        <div className="flex items-center justify-between gap-2 border-b border-slate-800 px-3 py-1.5 text-[11px] text-slate-400">
          <span className="truncate font-medium text-slate-300">{title}</span>
          <span className="flex items-center gap-2">
            {meta}
            <CopyButton text={sql} />
          </span>
        </div>
      )}
      <pre className="overflow-auto px-3 py-2 text-[11.5px] leading-relaxed text-slate-200" style={{ maxHeight }}>
        <code>{sql}</code>
      </pre>
    </div>
  );
}

export function DataTable({
  columns,
  rows,
  maxRows = 50,
  onRowClick,
  className,
  emptyText = "No rows",
  render,
}: {
  columns: string[];
  rows: Record<string, any>[];
  maxRows?: number;
  onRowClick?: (r: Record<string, any>) => void;
  className?: string;
  emptyText?: string;
  render?: (col: string, value: any, row: Record<string, any>) => React.ReactNode;
}) {
  if (!rows?.length) return <div className="rounded-md border bg-white px-3 py-4 text-center text-xs text-muted-foreground">{emptyText}</div>;
  const cols = columns?.length ? columns : Object.keys(rows[0]);
  return (
    <div className={cn("overflow-auto rounded-md border bg-white", className)}>
      <Table>
        <THead>
          <TR>
            {cols.map((c) => (
              <TH key={c}>{c}</TH>
            ))}
          </TR>
        </THead>
        <TBody>
          {rows.slice(0, maxRows).map((r, i) => (
            <TR key={i} onClick={onRowClick ? () => onRowClick(r) : undefined} className={onRowClick ? "cursor-pointer" : undefined}>
              {cols.map((c) => (
                <TD key={c} className="max-w-[280px] truncate tabular-nums">
                  {render ? render(c, r[c], r) : formatCell(r[c])}
                </TD>
              ))}
            </TR>
          ))}
        </TBody>
      </Table>
      {rows.length > maxRows && <div className="border-t px-3 py-1.5 text-[11px] text-muted-foreground">Showing {maxRows} of {rows.length} rows</div>}
    </div>
  );
}

export function StatCard({ label, value, sub, tone, icon }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: "red" | "amber" | "green" | "blue"; icon?: React.ReactNode }) {
  const toneCls = { red: "text-red-700", amber: "text-amber-700", green: "text-green-700", blue: "text-blue-700" }[tone ?? "blue"] ?? "";
  return (
    <Card className="px-4 py-3">
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        {label}
        {icon && <span className="text-slate-400">{icon}</span>}
      </div>
      <div className={cn("mt-1 text-2xl font-semibold tabular-nums", tone ? toneCls : "text-slate-900")}>{value}</div>
      {sub && <div className="mt-0.5 text-[11px] text-muted-foreground">{sub}</div>}
    </Card>
  );
}

export function KeyValue({ items }: { items: [string, React.ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1.5 text-[13px]">
      {items.map(([k, v]) => (
        <React.Fragment key={k}>
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="min-w-0 break-words text-slate-800">{v ?? "—"}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
}

export function TagList({ items, variant = "secondary" }: { items?: string[]; variant?: "secondary" | "outline" | "blue" }) {
  if (!items?.length) return <span className="text-xs text-muted-foreground">—</span>;
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((t) => (
        <Badge key={t} variant={variant}>
          {t}
        </Badge>
      ))}
    </div>
  );
}

/** Comma-separated text input bound to a string[] value. */
export function ListInput({ value, onChange, placeholder, className, id }: { value: string[]; onChange: (v: string[]) => void; placeholder?: string; className?: string; id?: string }) {
  const [text, setText] = React.useState((value ?? []).join(", "));
  React.useEffect(() => {
    setText((value ?? []).join(", "));
  }, [JSON.stringify(value)]);
  return (
    <input
      id={id}
      className={cn("h-8 w-full rounded-md border border-input bg-white px-2.5 text-[13px] outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100", className)}
      value={text}
      placeholder={placeholder}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => onChange(text.split(",").map((s) => s.trim()).filter(Boolean))}
    />
  );
}
export { TagInput, type TagOption } from "./TagInput";
