import * as React from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ArrowDown, ArrowUp, BarChart3, ChevronLeft, ChevronRight, MessageSquareText, Plus, Search, Star, StarOff } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@shared/services/api";
import { useAdminPrompts, usePromptSettings } from "@shared/hooks/prompts";
import { useApiMutation } from "@shared/hooks/queries";
import type { PromptItem } from "@shared/types";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle, Field, Input, NativeSelect, Switch, Table, TBody, TD, TH, THead, TR, Tabs, TabsContent, TabsList, TabsTrigger } from "@shared/components/ui";
import { EmptyState, ErrorState, Loading, PageBody, PageHeader, StatusBadge } from "@shared/components/common";
import { PromptCard } from "@shared/components/prompts/PromptCard";
import { IdentityPicker } from "@/pages/Studio/IdentityPicker";
import { timeAgo } from "@shared/lib/utils";

const SORTABLE: Record<string, string> = { title: "Prompt", domain: "Domain", category: "Category", status: "Status", featured_order: "Featured", updated: "Last updated" };

function SortHeader({ field, sort, onSort }: { field: string; sort: string; onSort: (s: string) => void }) {
  const on = sort.replace(/^-/, "") === field;
  const desc = sort.startsWith("-");
  return (
    <button className="inline-flex items-center gap-1 hover:text-slate-900" onClick={() => onSort(on && !desc ? `-${field}` : field)}>
      {SORTABLE[field]}
      {on && (desc ? <ArrowDown className="size-3" /> : <ArrowUp className="size-3" />)}
    </button>
  );
}

function CatalogTab() {
  const nav = useNavigate();
  const [sp, setSp] = useSearchParams();
  const get = (k: string) => sp.get(k) ?? "";
  const set = (k: string, v: string) => {
    const n = new URLSearchParams(sp);
    if (v) n.set(k, v);
    else n.delete(k);
    if (k !== "page") n.delete("page");
    setSp(n, { replace: true });
  };
  const [q, setQ] = React.useState(get("q"));
  React.useEffect(() => {
    const t = setTimeout(() => q !== get("q") && set("q", q), 300);
    return () => clearTimeout(t);
  }, [q]);
  const sort = get("sort") || "updated";
  const params = { q: get("q"), domain: get("domain"), category: get("category"), status: get("status"), featured: get("featured"), owner: get("owner"), sort, page: Number(get("page") || 1), page_size: 20 };
  const list = useAdminPrompts(params);
  const f = list.data?.facets;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-72">
          <Search className="absolute left-2 top-2 size-4 text-slate-400" />
          <Input className="pl-8" placeholder="Search title, description, text, tags" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search prompts" />
        </div>
        <NativeSelect className="w-44" aria-label="Domain" value={get("domain")} onChange={(e) => set("domain", e.target.value)}>
          <option value="">All domains</option>
          {f?.domains.map((d) => <option key={d.key} value={d.key}>{d.label}</option>)}
        </NativeSelect>
        <NativeSelect className="w-40" aria-label="Category" value={get("category")} onChange={(e) => set("category", e.target.value)}>
          <option value="">All categories</option>
          {f?.categories.map((c) => <option key={c} value={c}>{c}</option>)}
        </NativeSelect>
        <NativeSelect className="w-32" aria-label="Status" value={get("status")} onChange={(e) => set("status", e.target.value)}>
          <option value="">Any status</option>
          {["draft", "published", "archived"].map((s) => <option key={s} value={s}>{s}</option>)}
        </NativeSelect>
        <NativeSelect className="w-36" aria-label="Featured" value={get("featured")} onChange={(e) => set("featured", e.target.value)}>
          <option value="">Featured or not</option>
          <option value="yes">Featured</option>
          <option value="no">Not featured</option>
        </NativeSelect>
        <NativeSelect className="w-40" aria-label="Owner" value={get("owner")} onChange={(e) => set("owner", e.target.value)}>
          <option value="">Any owner</option>
          {f?.owners.map((o) => <option key={o} value={o}>{o}</option>)}
        </NativeSelect>
      </div>
      {list.isLoading ? <Loading rows={8} /> : list.error ? <ErrorState error={list.error} retry={list.refetch} /> : !list.data?.items.length ? (
        <EmptyState title="No prompts match" description="Change the filters, or create a prompt." />
      ) : (
        <>
          <Table>
            <THead>
              <TR>
                <TH><SortHeader field="title" sort={sort} onSort={(s) => set("sort", s)} /></TH>
                <TH>Description</TH>
                <TH><SortHeader field="domain" sort={sort} onSort={(s) => set("sort", s)} /></TH>
                <TH><SortHeader field="category" sort={sort} onSort={(s) => set("sort", s)} /></TH>
                <TH>Tags</TH>
                <TH><SortHeader field="status" sort={sort} onSort={(s) => set("sort", s)} /></TH>
                <TH><SortHeader field="featured_order" sort={sort} onSort={(s) => set("sort", s)} /></TH>
                <TH className="text-right">Uses</TH>
                <TH><SortHeader field="updated" sort={sort} onSort={(s) => set("sort", s)} /></TH>
                <TH>Actions</TH>
              </TR>
            </THead>
            <TBody>
              {list.data.items.map((p) => (
                <TR key={p.id}>
                  <TD className="max-w-56">
                    <Link className="font-medium text-blue-700 hover:underline" to={`/admin/prompts/${p.id}`}>{p.title}</Link>
                    <div className="text-[11px] text-slate-400">v{p.version} · {p.owner || "no owner"}{!p.is_active && " · inactive"}</div>
                  </TD>
                  <TD className="max-w-64 truncate text-xs text-slate-600" title={p.description}>{p.description || "—"}</TD>
                  <TD className="text-xs">{p.domain_label}</TD>
                  <TD className="text-xs">{p.category}</TD>
                  <TD className="max-w-40">
                    <div className="flex flex-wrap gap-1">{p.tags.slice(0, 3).map((t) => <Badge key={t} variant="outline">{t}</Badge>)}{p.tags.length > 3 && <span className="text-[11px] text-slate-400">+{p.tags.length - 3}</span>}</div>
                  </TD>
                  <TD>
                    <StatusBadge status={p.status} />
                    {p.approval_status === "pending" && <Badge variant="violet" className="ml-1">review</Badge>}
                  </TD>
                  <TD className="text-xs">{p.is_featured ? <span className="inline-flex items-center gap-1 text-amber-700"><Star className="size-3 fill-amber-400 text-amber-500" /> #{p.featured_order}</span> : <span className="text-slate-400">—</span>}</TD>
                  <TD className="text-right text-xs tabular-nums">{p.usage_count ?? 0}</TD>
                  <TD className="text-xs text-slate-500">{timeAgo(p.updated_at)}</TD>
                  <TD><Button size="sm" variant="outline" onClick={() => nav(`/admin/prompts/${p.id}`)}>Edit</Button></TD>
                </TR>
              ))}
            </TBody>
          </Table>
          <div className="flex items-center justify-between text-xs text-slate-500">
            <span>{list.data.total} prompts</span>
            <span className="flex items-center gap-2">
              <Button size="sm" variant="outline" disabled={list.data.page <= 1} onClick={() => set("page", String(list.data!.page - 1))} aria-label="Previous page"><ChevronLeft /></Button>
              Page {list.data.page} of {list.data.pages}
              <Button size="sm" variant="outline" disabled={list.data.page >= list.data.pages} onClick={() => set("page", String(list.data!.page + 1))} aria-label="Next page"><ChevronRight /></Button>
            </span>
          </div>
        </>
      )}
    </div>
  );
}

/** Choose, order and limit the prompts on the landing page, with a live preview of the arrangement. */
function FeaturedTab() {
  const qc = useQueryClient();
  const featured = useAdminPrompts({ featured: "yes", sort: "featured_order", page_size: 100 });
  const candidates = useAdminPrompts({ featured: "no", status: "published", sort: "title", page_size: 100 });
  const settings = usePromptSettings();
  const [order, setOrder] = React.useState<PromptItem[] | null>(null);
  React.useEffect(() => {
    if (featured.data) setOrder(featured.data.items);
  }, [featured.data]);
  const canFeature = featured.data?.identity.can_feature;
  const limit = settings.data?.featured_limit ?? 6;
  const dirty = !!order && !!featured.data && order.map((p) => p.id).join() !== featured.data.items.map((p) => p.id).join();

  const save = useApiMutation(() => api.put("/api/admin/prompts/featured/order", { ids: (order ?? []).map((p) => p.id) }), {
    invalidate: [["admin-prompts"], ["prompts"]],
    success: "Featured prompts saved",
  });
  const saveSettings = useApiMutation((v: { featured_limit?: number; default_tab?: string }) => api.put("/api/admin/prompts/settings", v), {
    invalidate: [["admin-prompts", "settings"], ["prompts", "featured"]],
    success: "Landing page settings saved",
  });
  const toggleActive = async (p: PromptItem) => {
    try {
      await api.post(`/api/admin/prompts/${p.id}/feature`, { is_active: !p.is_active });
      qc.invalidateQueries({ queryKey: ["admin-prompts"] });
      qc.invalidateQueries({ queryKey: ["prompts"] });
    } catch (e: any) {
      toast.error(e.message);
    }
  };
  const move = (i: number, d: number) => {
    if (!order) return;
    const n = [...order];
    [n[i], n[i + d]] = [n[i + d], n[i]];
    setOrder(n);
  };
  if (featured.isLoading || !order) return <Loading rows={5} />;
  const live = order.filter((p) => p.status === "published" && p.is_active).slice(0, limit);
  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="space-y-4">
        <Card>
          <CardHeader><CardTitle>Featured prompts, in display order</CardTitle></CardHeader>
          <CardContent className="space-y-1.5">
            {!order.length && <p className="text-xs text-muted-foreground">Nothing is featured yet. Add prompts from the list below.</p>}
            {order.map((p, i) => (
              <div key={p.id} className={`flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-[13px] ${i >= limit ? "bg-slate-50 opacity-70" : "bg-white"}`}>
                <span className="w-5 text-right text-xs tabular-nums text-slate-400">{i + 1}</span>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-slate-800">{p.title}</div>
                  <div className="text-[11px] text-slate-500">
                    {p.domain_label}
                    {p.status !== "published" && <> · <span className="text-amber-700">{p.status}: not shown</span></>}
                    {i >= limit && <> · beyond the limit of {limit}</>}
                  </div>
                </div>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-500" title="Inactive prompts stay featured but are hidden from users">
                  <Switch checked={p.is_active} onCheckedChange={() => toggleActive(p)} disabled={!canFeature} aria-label={`Active: ${p.title}`} /> active
                </label>
                <Button size="sm" variant="ghost" disabled={!canFeature || i === 0} onClick={() => move(i, -1)} aria-label={`Move ${p.title} up`}><ArrowUp /></Button>
                <Button size="sm" variant="ghost" disabled={!canFeature || i === order.length - 1} onClick={() => move(i, 1)} aria-label={`Move ${p.title} down`}><ArrowDown /></Button>
                <Button size="sm" variant="ghost" disabled={!canFeature} onClick={() => setOrder(order.filter((x) => x.id !== p.id))} aria-label={`Unfeature ${p.title}`}><StarOff /></Button>
              </div>
            ))}
            <div className="flex items-center gap-2 pt-2">
              <Button onClick={() => save.mutate(undefined)} disabled={!canFeature || !dirty || save.isPending}>Save order</Button>
              {dirty && <Button variant="outline" onClick={() => setOrder(featured.data!.items)}>Discard changes</Button>}
              {!canFeature && <span className="text-xs text-muted-foreground">Only an admin can change featured prompts.</span>}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Add a published prompt</CardTitle></CardHeader>
          <CardContent className="max-h-72 space-y-1 overflow-y-auto">
            {(candidates.data?.items ?? []).filter((p) => !order.some((o) => o.id === p.id)).map((p) => (
              <div key={p.id} className="flex items-center gap-2 text-[13px]">
                <span className="min-w-0 flex-1 truncate">{p.title} <span className="text-[11px] text-slate-400">· {p.domain_label}</span></span>
                <Button size="sm" variant="outline" disabled={!canFeature} onClick={() => setOrder([...order, p])}><Star /> Feature</Button>
              </div>
            ))}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Landing page settings</CardTitle></CardHeader>
          <CardContent className="grid gap-3 sm:grid-cols-2">
            <Field label="Featured prompts shown" hint="The rest stay featured but are not displayed">
              <Input type="number" min={1} max={24} defaultValue={limit} key={limit} disabled={!canFeature}
                     onBlur={(e) => Number(e.target.value) !== limit && saveSettings.mutate({ featured_limit: Number(e.target.value) })} />
            </Field>
            <Field label="Default tab for a new conversation">
              <NativeSelect value={settings.data?.default_tab ?? "featured"} disabled={!canFeature} onChange={(e) => saveSettings.mutate({ default_tab: e.target.value })}>
                <option value="featured">Featured</option>
                <option value="favorites">My Favorites</option>
                <option value="library">Prompt Library</option>
              </NativeSelect>
            </Field>
          </CardContent>
        </Card>
      </div>
      <Card>
        <CardHeader><CardTitle>Landing page preview</CardTitle></CardHeader>
        <CardContent>
          <div className="rounded-lg border bg-slate-50 p-4" data-testid="featured-preview">
            <h3 className="text-center text-[15px] font-semibold text-slate-900">Ask about your security posture</h3>
            <div className="mt-3 grid gap-2 sm:grid-cols-2">
              {live.map((p) => <PromptCard key={p.id} prompt={p} variant="featured" />)}
            </div>
            {!live.length && <p className="text-center text-xs text-muted-foreground">No featured prompt would be shown.</p>}
          </div>
          <p className="mt-2 text-[11px] text-muted-foreground">Shows the saved and unsaved order; drafts, archived and inactive prompts are left out, as users would see it.</p>
        </CardContent>
      </Card>
    </div>
  );
}

export default function PromptsAdminPage() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "catalog";
  return (
    <>
      <PageHeader
        icon={<MessageSquareText className="size-4" />}
        title="Prompt Management"
        description="Curate the prompts analysts start conversations from. Only published, active prompts reach users; selecting one still goes through the agent's normal planning and governance."
        actions={
          <>
            <IdentityPicker />
            <Button variant="outline" asChild><Link to="/admin/prompts/analytics"><BarChart3 /> Usage analytics</Link></Button>
            <Button asChild><Link to="/admin/prompts/new"><Plus /> New prompt</Link></Button>
          </>
        }
      />
      <PageBody>
        <Tabs value={tab} onValueChange={(v) => setSp(v === "catalog" ? {} : { tab: v }, { replace: true })}>
          <TabsList>
            <TabsTrigger value="catalog">All prompts</TabsTrigger>
            <TabsTrigger value="featured"><Star /> Featured on landing page</TabsTrigger>
          </TabsList>
          <TabsContent value="catalog"><CatalogTab /></TabsContent>
          <TabsContent value="featured"><FeaturedTab /></TabsContent>
        </Tabs>
      </PageBody>
    </>
  );
}
