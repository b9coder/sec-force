import * as React from "react";
import { Play } from "lucide-react";
import type { PromptItem } from "@shared/types";
import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, Field, Input, NativeSelect } from "@shared/components/ui";
import { resolvePromptText, validateValues } from "@shared/lib/prompts";

/** Collects a prompt's input variables, validates them and shows the resolved text before it is sent. */
export function PromptVariablesDialog({ prompt, onOpenChange, onSubmit }: {
  prompt: PromptItem | null;
  onOpenChange: (open: boolean) => void;
  onSubmit: (p: PromptItem, values: Record<string, string>) => void;
}) {
  const [values, setValues] = React.useState<Record<string, string>>({});
  const [touched, setTouched] = React.useState(false);
  React.useEffect(() => {
    setValues(Object.fromEntries((prompt?.variables ?? []).map((v) => [v.name, v.default ?? ""])));
    setTouched(false);
  }, [prompt?.id]);
  if (!prompt) return null;
  const errors = validateValues(prompt.variables, values);
  const valid = Object.keys(errors).length === 0;
  const submit = () => {
    setTouched(true);
    if (valid) onSubmit(prompt, values);
  };
  return (
    <Dialog open={!!prompt} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{prompt.title}</DialogTitle>
          <DialogDescription>{prompt.description || "Fill in the details, check the question, then run it."}</DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          {prompt.variables.map((v) => {
            const id = `pv-${v.name}`;
            const err = touched ? errors[v.name] : undefined;
            return (
              <Field key={v.name} label={`${v.label || v.name}${v.required ? " *" : ""}`} hint={err ?? v.description}>
                {v.type === "select" ? (
                  <NativeSelect id={id} value={values[v.name] ?? ""} onChange={(e) => setValues({ ...values, [v.name]: e.target.value })} aria-invalid={!!err}>
                    {!v.required && <option value="">—</option>}
                    {(v.options ?? []).map((o) => (
                      <option key={o} value={o}>
                        {o}
                      </option>
                    ))}
                  </NativeSelect>
                ) : (
                  <Input
                    id={id}
                    type={v.type === "number" ? "number" : "text"}
                    value={values[v.name] ?? ""}
                    maxLength={200}
                    placeholder={v.default ?? ""}
                    onChange={(e) => setValues({ ...values, [v.name]: e.target.value })}
                    aria-invalid={!!err}
                    className={err ? "border-red-400" : undefined}
                  />
                )}
              </Field>
            );
          })}
          <div className="rounded-md border bg-slate-50 px-3 py-2">
            <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Question that will be sent</div>
            <p className="mt-1 text-[13px] text-slate-800" data-testid="resolved-prompt">
              {resolvePromptText(prompt, values)}
            </p>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={touched && !valid}>
              <Play /> Run prompt
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
