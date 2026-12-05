import * as React from "react";
import { Bookmark, BookmarkCheck, Variable } from "lucide-react";
import type { PromptItem } from "@shared/types";
import { Tip } from "@shared/components/ui";
import { DomainBadge } from "@shared/components/common";
import { cn } from "@shared/lib/utils";
import { promptIcon } from "@shared/lib/prompts";

export function DomainLabel({ prompt, className }: { prompt: Pick<PromptItem, "domain" | "domain_label">; className?: string }) {
  if (prompt.domain === "cross_domain")
    return (
      <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border bg-white px-1.5 py-0.5 text-[11px] font-medium text-slate-700", className)}>
        <span className="size-2 rounded-sm bg-gradient-to-br from-blue-500 to-violet-500" />
        {prompt.domain_label}
      </span>
    );
  return <DomainBadge domain={prompt.domain} className={className} />;
}

export function BookmarkButton({ prompt, onToggle, className }: { prompt: PromptItem; onToggle?: (p: PromptItem, favorite: boolean) => void; className?: string }) {
  if (!onToggle) return null;
  const on = !!prompt.is_favorite;
  const label = on ? "Remove from favorites" : "Add to favorites";
  return (
    <Tip content={label}>
      <button
        type="button"
        aria-label={label}
        aria-pressed={on}
        onClick={(e) => {
          e.stopPropagation();
          onToggle(prompt, !on);
        }}
        className={cn("rounded p-1 transition-colors", on ? "text-amber-500 hover:text-amber-600" : "text-slate-300 hover:text-slate-500", className)}
      >
        {on ? <BookmarkCheck className="size-4 fill-amber-100" /> : <Bookmark className="size-4" />}
      </button>
    </Tip>
  );
}

/**
 * One prompt. `variant="featured"` keeps the landing page's original card (the prompt wording itself, two columns);
 * `variant="library"` shows title, description and labels for scanning a larger catalogue.
 */
export function PromptCard({ prompt, onRun, onToggleFavorite, disabled, variant = "library" }: {
  prompt: PromptItem;
  onRun?: (p: PromptItem) => void;
  onToggleFavorite?: (p: PromptItem, favorite: boolean) => void;
  disabled?: boolean;
  variant?: "featured" | "library";
}) {
  const Icon = promptIcon(prompt.icon);
  const hasVars = prompt.variables?.length > 0;
  return (
    <div
      className={cn(
        "group relative flex flex-col rounded-lg border bg-white text-left shadow-[var(--shadow-card)] transition-colors",
        !disabled && "hover:border-blue-300 hover:bg-blue-50/40",
      )}
      data-testid="prompt-card"
    >
      <button
        type="button"
        disabled={disabled}
        onClick={() => onRun?.(prompt)}
        className="flex flex-1 flex-col gap-1.5 rounded-lg px-3.5 py-3 pr-9 text-left disabled:cursor-not-allowed disabled:opacity-60"
        title={prompt.text}
      >
        {variant === "featured" ? (
          <span className="text-[13px] text-slate-700">{prompt.text}</span>
        ) : (
          <>
            <span className="flex items-start gap-2">
              <Icon className="mt-0.5 size-3.5 shrink-0 text-blue-600" />
              <span className="text-[13px] font-medium leading-snug text-slate-800">{prompt.title}</span>
            </span>
            <span className="line-clamp-2 text-[12px] leading-snug text-slate-500">{prompt.description || prompt.text}</span>
          </>
        )}
        <span className="mt-auto flex flex-wrap items-center gap-1.5 pt-0.5">
          <DomainLabel prompt={prompt} />
          {variant === "library" && <span className="text-[11px] text-slate-500">{prompt.category}</span>}
          {hasVars && (
            <span className="inline-flex items-center gap-0.5 text-[11px] text-violet-700">
              <Variable className="size-3" /> needs input
            </span>
          )}
        </span>
      </button>
      <BookmarkButton prompt={prompt} onToggle={onToggleFavorite} className="absolute right-1.5 top-1.5" />
    </div>
  );
}
