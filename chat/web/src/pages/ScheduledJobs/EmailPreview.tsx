import * as React from "react";
import { Mail, Send } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field } from "@shared/components/ui";
import { ListInput } from "@shared/components/common";

/** Sandboxed iframe for rendered email HTML (no scripts). */
export function EmailFrame({ html, src, height = 640 }: { html?: string; src?: string; height?: number }) {
  return <iframe title="Email preview" sandbox="" className="w-full rounded-md border bg-white" style={{ height }} srcDoc={html} src={html ? undefined : src} />;
}

export function EmailPreviewDialog({ open, onOpenChange, title, html, src }: { open: boolean; onOpenChange: (v: boolean) => void; title: string; html?: string; src?: string }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Mail className="size-4" /> {title}</DialogTitle>
        </DialogHeader>
        <EmailFrame html={html} src={src} height={560} />
      </DialogContent>
    </Dialog>
  );
}

export function TestEmailDialog({ open, onOpenChange, defaultRecipients = [] }: { open: boolean; onOpenChange: (v: boolean) => void; defaultRecipients?: string[] }) {
  const [to, setTo] = React.useState<string[]>(defaultRecipients);
  React.useEffect(() => {
    if (open) setTo(defaultRecipients);
  }, [open]);
  const send = useApiMutation(() => api.post<{ status: string; mode: string }>("/api/email/test", { recipients: to }), {
    invalidate: [["outbox"]],
    success: (m) => (m.mode === "dev" ? "Test email written to the dev outbox (not delivered)" : `Test email ${m.status}`),
    onSuccess: () => onOpenChange(false),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Send a test email</DialogTitle>
          <DialogDescription>Uses the current email settings. In dev mode the message is stored in the outbox and as an .eml file instead of being delivered.</DialogDescription>
        </DialogHeader>
        <Field label="Recipients"><ListInput value={to} onChange={setTo} placeholder="you@example.com" /></Field>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={!to.length || send.isPending} onClick={() => send.mutate(undefined)}><Send /> Send test</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
