/* A list of values edited as removable chips: type and press Enter (or comma) to add, pick from suggestions,
   Backspace on an empty input removes the last one. Values outside the suggestions can be flagged. */
import * as React from "react";
import { X } from "lucide-react";
import { cn } from "@shared/lib/utils";

export interface TagOption { value: string; label?: string; note?: string }

export function TagInput({ value, onChange, options, placeholder, disabled, id, restrict = false, unknownLabel = "not found", className }: {
  value: string[]; onChange: (v: string[]) => void; options?: TagOption[]; placeholder?: string; disabled?: boolean; id?: string;
  /** only allow values from `options` */
  restrict?: boolean; unknownLabel?: string; className?: string;
}) {
  const [text, setText] = React.useState("");
  const [open, setOpen] = React.useState(false);
  const list = value ?? [];
  const known = React.useMemo(() => new Map((options ?? []).map((o) => [o.value, o])), [options]);
  const add = (raw: string) => {
    const v = raw.trim();
    if (!v) return;
    if (restrict && options && !known.has(v)) return;
    if (!list.some((x) => x.toLowerCase() === v.toLowerCase())) onChange([...list, v]);
    setText("");
  };
  const remove = (v: string) => onChange(list.filter((x) => x !== v));
  const q = text.trim().toLowerCase();
  const suggestions = (options ?? []).filter((o) => !list.includes(o.value) && (!q || o.value.toLowerCase().includes(q) || (o.label ?? "").toLowerCase().includes(q))).slice(0, 8);
  return (
    <div className={cn("relative", className)}>
      <div className={cn("flex min-h-8 flex-wrap items-center gap-1 rounded-md border border-input bg-white px-1.5 py-1 focus-within:border-blue-400 focus-within:ring-2 focus-within:ring-blue-100", disabled && "bg-slate-50")}>
        {list.map((v) => {
          const o = known.get(v);
          const unknown = !!options && !o;
          return (
            <span key={v} data-testid="tag" title={unknown ? unknownLabel : o?.note}
              className={cn("inline-flex items-center gap-1 rounded border px-1.5 py-px text-[12px]", unknown ? "border-amber-300 bg-amber-50 text-amber-900" : "border-slate-200 bg-slate-50 text-slate-700")}>
              {o?.label && o.label !== v ? <>{o.label} <span className="font-mono text-[10.5px] text-slate-400">{v}</span></> : v}
              {unknown && <span className="text-[10.5px]">({unknownLabel})</span>}
              {!disabled && (
                <button type="button" aria-label={`Remove ${v}`} className="text-slate-400 hover:text-red-600" onClick={() => remove(v)}>
                  <X className="size-3" />
                </button>
              )}
            </span>
          );
        })}
        {!disabled && (
          <input id={id} value={text} placeholder={list.length ? "" : placeholder} className="h-6 min-w-[8rem] flex-1 bg-transparent px-1 text-[13px] outline-none"
            onChange={(e) => { setText(e.target.value); setOpen(true); }}
            onFocus={() => setOpen(true)}
            onBlur={() => { setTimeout(() => setOpen(false), 150); if (!restrict) add(text); }}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(restrict && suggestions[0] && !known.has(text.trim()) ? suggestions[0].value : text); }
              else if (e.key === "Backspace" && !text && list.length) remove(list[list.length - 1]);
            }} />
        )}
      </div>
      {open && !disabled && suggestions.length > 0 && (
        <div className="absolute z-20 mt-1 max-h-56 w-full overflow-auto rounded-md border bg-white py-1 shadow-md" role="listbox">
          {suggestions.map((o) => (
            <button key={o.value} type="button" role="option" aria-selected={false} className="flex w-full items-center justify-between gap-2 px-2 py-1 text-left text-[12.5px] hover:bg-slate-50"
              onMouseDown={(e) => { e.preventDefault(); add(o.value); }}>
              <span>{o.label ?? o.value} {o.label && <span className="font-mono text-[10.5px] text-slate-400">{o.value}</span>}</span>
              {o.note && <span className="text-[10.5px] text-slate-400">{o.note}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
