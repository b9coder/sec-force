import * as React from "react";
import { UserCog } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { getIdentity, setIdentity } from "@shared/services/api";
import { useStudioOverview } from "@shared/hooks/studio";
import { InfoTip, Input, NativeSelect } from "@shared/components/ui";

export function IdentityPicker() {
  const qc = useQueryClient();
  const ov = useStudioOverview();
  const current = getIdentity();
  const [user, setUser] = React.useState(current?.user ?? "");
  const roles = ov.data?.identity.roles ?? ["admin", "sme", "approver", "analyst", "contractor"];
  const apply = (u: string, r: string) => {
    setIdentity(u || r ? { user: u || "local-user", role: r || "admin" } : null);
    qc.invalidateQueries();
  };
  return (
    <div className="flex items-center gap-2 text-xs text-slate-600" title="SecForce has no login yet. Governance actions are attributed to this name and role.">
      <UserCog className="size-4 text-slate-400" />
      <span>Acting as</span>
      <InfoTip label="Acting as" content="SecForce has no login yet. Enter your name and pick a role: SMEs and admins create and edit drafts; approvers and admins approve, publish, retire and restore. Every action is recorded under this name and role." />
      <Input className="h-7 w-32 text-xs" placeholder={ov.data?.identity.user ?? "user"} value={user} onChange={(e) => setUser(e.target.value)} onBlur={() => apply(user, current?.role ?? ov.data?.identity.role ?? "admin")} />
      <NativeSelect className="h-7 w-28 text-xs" value={current?.role ?? ov.data?.identity.role ?? "admin"} onChange={(e) => apply(user || current?.user || "", e.target.value)}>
        {roles.map((r) => <option key={r} value={r}>{r}</option>)}
      </NativeSelect>
    </div>
  );
}
