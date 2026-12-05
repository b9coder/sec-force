import * as React from "react";
import { BookMarked, ChevronLeft, ChevronRight, Library, Search, Star, X } from "lucide-react";
import type { PromptItem } from "@shared/types";
import { Button, Input, NativeSelect, Tabs, TabsList, TabsTrigger } from "@shared/components/ui";
import { EmptyState, ErrorState, Loading } from "@shared/components/common";
import { getIdentity } from "@shared/services/api";
import { useFavoritePrompts, useFeaturedPrompts, usePromptCategories, usePromptDomains, usePromptLibrary, useToggleFavorite } from "@shared/hooks/prompts";
import { EXECUTION_TYPE_LABELS } from "@shared/lib/prompts";
import { cn } from "@shared/lib/utils";
import { PromptCard } from "./PromptCard";
import { PromptVariablesDialog } from "./PromptVariablesDialog";

export type PromptTab = "favorites" | "featured" | "library";
const TABS: PromptTab[] = ["favorites", "featured", "library"];
const tabKey = () => `secforce.prompts.tab.${getIdentity()?.user ?? "default"}`;
const PAGE_SIZE = 12;

function useDebounced<T>(v: T, ms = 250): T {
  const [d, setD] = React.useState(v);
  React.useEffect(() => {
    const t = setTimeout(() => setD(v), ms);
    return () => clearTimeout(t);
  }, [v, ms]);
  return d;
}

/**
 * The new-conversation prompt picker: My Favorites, Featured (admin-curated, the default) and the searchable Prompt Library.
 * Everything comes from /api/prompts; choosing a prompt calls `onRun` with the prompt and any input values.
 */
export function PromptLauncher({ onRun, disabled }: { onRun: (p: PromptItem, values: Record<string, string>) => void; disabled?: boolean }) {
  const featured = useFeaturedPrompts();
  const [tab, setTabState] = React.useState<PromptTab | null>(() => {
    const saved = typeof localStorage !== "undefined" ? (localStorage.getItem(tabKey()) as PromptTab | null) : null;
    return saved && TABS.includes(saved) ? saved : null;
  });
  const active: PromptTab = tab ?? ((featured.data?.default_tab as PromptTab) || "featured");
  const setTab = (t: PromptTab) => {
    setTabState(t);
    try {
      localStorage.setItem(tabKey(), t);
    } catch {
      /* private mode */
    }
  };

  const [q, setQ] = React.useState("");
  const dq = useDebounced(q.trim());
  const [domains, setDomains] = React.useState<string[]>([]);
  const [category, setCategory] = React.useState("");
  const [execType, setExecType] = React.useState("");
  const [sort, setSort] = React.useState("recent");
  const [page, setPage] = React.useState(1);
  React.useEffect(() => setPage(1), [dq, domains.join(","), category, execType, sort]);

  const domainParam = domains.join(",");
  const favorites = useFavoritePrompts(active === "favorites" ? dq : "", active === "favorites" ? domainParam : "");
  const library = usePromptLibrary({ q: dq, domain: domainParam, category, execution_type: execType, sort, page, page_size: PAGE_SIZE }, active === "library");
  const domainFacets = usePromptDomains();
  const categoryFacets = usePromptCategories(domainParam);
  const toggle = useToggleFavorite();
  const onToggleFavorite = (prompt: PromptItem, favorite: boolean) => toggle.mutate({ prompt, favorite });

  const [needsInput, setNeedsInput] = React.useState<PromptItem | null>(null);
  const run = (p: PromptItem) => (p.variables?.length ? setNeedsInput(p) : onRun(p, {}));

  const featuredItems = (featured.data?.items ?? []).filter((p) => !dq || `${p.title} ${p.text} ${p.description} ${p.tags.join(" ")}`.toLowerCase().includes(dq.toLowerCase()));
  const toggleDomain = (k: string) => setDomains((d) => (d.includes(k) ? d.filter((x) => x !== k) : [...d, k]));
  const clearFilters = () => {
    setDomains([]);
    setCategory("");
    setExecType("");
  };
  const filtersOn = domains.length > 0 || !!category || !!execType;

  return (
    <div className="mx-auto mt-6 max-w-3xl text-left">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-56 flex-1">
          <Search className="absolute left-2.5 top-2.5 size-4 text-slate-400" />
          <Input
            className="h-9 pl-8"
            placeholder="Search prompts by title, description, text or tag"
            aria-label="Search prompts"
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              if (e.target.value && active === "featured") setTab("library");
            }}
          />
          {q && (
            <button className="absolute right-2 top-2.5 text-slate-400 hover:text-slate-600" aria-label="Clear search" onClick={() => setQ("")}>
              <X className="size-4" />
            </button>
          )}
        </div>
        <Tabs value={active} onValueChange={(v) => setTab(v as PromptTab)}>
          <TabsList className="h-9">
            <TabsTrigger value="favorites" className="py-1.5">
              <BookMarked /> My Favorites
            </TabsTrigger>
            <TabsTrigger value="featured" className="py-1.5">
              <Star /> Featured
            </TabsTrigger>
            <TabsTrigger value="library" className="py-1.5">
              <Library /> Prompt Library
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>

      {active !== "featured" && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5" aria-label="Prompt filters">
          {(domainFacets.data ?? []).map((d) => (
            <button
              key={d.key}
              type="button"
              aria-pressed={domains.includes(d.key)}
              onClick={() => toggleDomain(d.key)}
              className={cn(
                "rounded-full border px-2.5 py-1 text-[11.5px] transition-colors",
                domains.includes(d.key) ? "border-blue-300 bg-blue-50 text-blue-800" : "bg-white text-slate-600 hover:border-slate-300",
              )}
            >
              {d.label}
            </button>
          ))}
          {active === "library" && (
            <>
              <NativeSelect className="h-7 w-auto text-xs" aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
                <option value="">All categories</option>
                {(categoryFacets.data ?? []).map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ))}
              </NativeSelect>
              <NativeSelect className="h-7 w-auto text-xs" aria-label="Execution type" value={execType} onChange={(e) => setExecType(e.target.value)}>
                <option value="">Any analysis type</option>
                {Object.entries(EXECUTION_TYPE_LABELS).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </NativeSelect>
              <NativeSelect className="ml-auto h-7 w-auto text-xs" aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value)}>
                <option value="recent">Recently added</option>
                <option value="alpha">A to Z</option>
                <option value="popular">Most used</option>
              </NativeSelect>
            </>
          )}
          {filtersOn && (
            <button className="text-[11.5px] text-blue-700 hover:underline" onClick={clearFilters}>
              Clear filters
            </button>
          )}
        </div>
      )}

      <div className="mt-3">
        {active === "featured" &&
          (featured.isLoading ? (
            <Loading rows={2} />
          ) : featured.error ? (
            <ErrorState error={featured.error} retry={featured.refetch} />
          ) : featuredItems.length === 0 ? (
            <EmptyState title="No featured prompts yet" description="Administrators choose featured prompts in the Admin portal." action={<Button size="sm" variant="outline" onClick={() => setTab("library")}>Browse the Prompt Library</Button>} />
          ) : (
            <>
              <div className="grid gap-2 sm:grid-cols-2">
                {featuredItems.map((p) => (
                  <PromptCard key={p.id} variant="featured" prompt={p} onRun={run} onToggleFavorite={onToggleFavorite} disabled={disabled} />
                ))}
              </div>
              <div className="mt-3 text-center">
                <button className="text-[12.5px] font-medium text-blue-700 hover:underline" onClick={() => setTab("library")}>
                  View all prompts
                </button>
              </div>
            </>
          ))}

        {active === "favorites" &&
          (favorites.isLoading ? (
            <Loading rows={2} />
          ) : favorites.error ? (
            <ErrorState error={favorites.error} retry={favorites.refetch} />
          ) : !favorites.data?.items.length ? (
            <EmptyState
              icon={<BookMarked className="size-7" />}
              title={dq || filtersOn ? "No favorites match" : "You have not bookmarked any prompts yet"}
              description={dq || filtersOn ? "Try another search or clear the filters." : "Bookmark prompts you use often and they will appear here."}
              action={<Button size="sm" variant="outline" onClick={() => setTab("library")}>Explore the Prompt Library</Button>}
            />
          ) : (
            <div className="grid gap-2 sm:grid-cols-2">
              {favorites.data.items.map((p) => (
                <PromptCard key={p.id} prompt={p} onRun={run} onToggleFavorite={onToggleFavorite} disabled={disabled} />
              ))}
            </div>
          ))}

        {active === "library" &&
          (library.isLoading ? (
            <Loading rows={3} />
          ) : library.error ? (
            <ErrorState error={library.error} retry={library.refetch} />
          ) : !library.data?.items.length ? (
            <EmptyState title="No prompts match" description="Try a different search, or clear the filters." action={filtersOn ? <Button size="sm" variant="outline" onClick={clearFilters}>Clear filters</Button> : undefined} />
          ) : (
            <>
              <div className="grid gap-2 sm:grid-cols-2">
                {library.data.items.map((p) => (
                  <PromptCard key={p.id} prompt={p} onRun={run} onToggleFavorite={onToggleFavorite} disabled={disabled} />
                ))}
              </div>
              <div className="mt-3 flex items-center justify-between text-[12px] text-slate-500">
                <span>
                  {library.data.total} prompt{library.data.total === 1 ? "" : "s"}
                </span>
                {library.data.pages > 1 && (
                  <span className="flex items-center gap-2">
                    <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page">
                      <ChevronLeft />
                    </Button>
                    Page {library.data.page} of {library.data.pages}
                    <Button size="sm" variant="outline" disabled={page >= library.data.pages} onClick={() => setPage(page + 1)} aria-label="Next page">
                      <ChevronRight />
                    </Button>
                  </span>
                )}
              </div>
            </>
          ))}
      </div>

      <PromptVariablesDialog
        prompt={needsInput}
        onOpenChange={(o) => !o && setNeedsInput(null)}
        onSubmit={(p, values) => {
          setNeedsInput(null);
          onRun(p, values);
        }}
      />
    </div>
  );
}
