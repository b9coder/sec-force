import { ClipboardList } from "lucide-react";
import type { Insight, ProposedAction } from "@shared/types";
import { Badge, Tip } from "@shared/components/ui";
import { AppLink } from "@shared/lib/apps";

const APPROVAL: Record<string, string> = {
  none: "no approval needed",
  owner: "owner approval",
  change_approval: "change approval",
  risk_owner: "risk owner approval",
  ciso: "CISO approval",
};

function ActionRow({ a }: { a: ProposedAction }) {
  return (
    <li className="rounded-md border border-slate-200 bg-white px-3 py-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[13px] font-medium text-slate-900">{a.name}</span>
        <Badge variant="outline" className="text-[10.5px]">{a.type.replace("_", " ")}</Badge>
        {a.owner_role && <Badge variant="blue" className="text-[10.5px]">{a.owner_role}</Badge>}
        {a.due_in_days != null && <Badge variant="amber" className="text-[10.5px]">within {a.due_in_days} day{a.due_in_days === 1 ? "" : "s"}</Badge>}
        <span className="text-[11px] text-muted-foreground">{APPROVAL[a.approval ?? "none"] ?? a.approval}</span>
      </div>
      <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-[12.5px] text-slate-800">
        {a.proposals.map((p, n) => <li key={n}>{p}</li>)}
        {a.more > 0 && <li className="list-none text-muted-foreground">and {a.more} more record{a.more === 1 ? "" : "s"}</li>}
      </ul>
      <div className="mt-1 text-[11px] text-muted-foreground">
        <Tip content={a.rationale || a.why}><span>Why: {a.why}</span></Tip>
        {" · "}
        <AppLink to={`/admin/studio/action/${encodeURIComponent(a.key)}`} className="hover:underline">{a.key}{a.version ? ` v${a.version}` : ""}</AppLink>
      </div>
    </li>
  );
}

/** Governed actions from the Actions Catalog that match this signal's outcome. Proposals only: nothing is executed. */
export function ProposedActions({ insight }: { insight: Insight }) {
  const actions = insight.proposed_actions ?? [];
  if (!actions.length) return null;
  return (
    <div className="mt-3 rounded-md border border-emerald-100 bg-emerald-50/50 px-3 py-2">
      <div className="mb-1.5 flex items-center gap-1.5 text-[13px] font-medium text-emerald-900">
        <ClipboardList className="size-4 text-emerald-700" /> Proposed actions
        <span className="text-[11px] font-normal text-muted-foreground">from the Actions Catalog; proposals only, nothing has been carried out</span>
      </div>
      <ul className="space-y-1.5">
        {actions.map((a) => <ActionRow key={a.key} a={a} />)}
      </ul>
    </div>
  );
}
