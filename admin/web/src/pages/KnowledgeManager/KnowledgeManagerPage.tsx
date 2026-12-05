/* AI Knowledge Manager: a conversational workspace where SMEs create, validate and govern the knowledge the Data Analysis
   Agent uses. The agent (a separate LangGraph workflow in the admin API) proposes; people edit, approve and publish. */
import * as React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useQueryClient } from "@tanstack/react-query";
import { Archive, Bot, BrainCircuit, ChevronDown, ChevronRight, MessageSquarePlus, Send, User, Wrench } from "lucide-react";
import { api } from "@shared/services/api";
import { useApiMutation } from "@shared/hooks/queries";
import { Badge, Button, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@shared/components/ui";
import { EmptyState, PageBody, PageHeader, Spinner } from "@shared/components/common";
import { cn, timeAgo } from "@shared/lib/utils";
import { IdentityPicker } from "@/pages/Studio/IdentityPicker";
import { KM, type KmChangeSet, type KmMessage, type KmSession, type KmTurn, findingsOf, useKmChangeSet, useKmChangeSets, useKmMeta, useKmSession, useKmSessions } from "./model";
import { ChangePlanPanel, GovernancePanel, PreviewPanel, ValidationPanel } from "./panels";

const LAST_SESSION = "secforce.km.session";

function ApprovalQueue({ active, onPick }: { active: string | null; onPick: (id: string) => void }) {
  const submitted = useKmChangeSets("submitted");
  const approved = useKmChangeSets("approved");
  const rows = [...(submitted.data ?? []), ...(approved.data ?? [])];
  return (
    <div className="border-t p-1.5" aria-label="Awaiting approval">
      <div className="px-1.5 py-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Awaiting approval ({rows.length})</div>
      {rows.length === 0 && <p className="px-2 pb-2 text-xs text-slate-500">Nothing to review.</p>}
      {rows.map((c) => (
        <button key={c.id} onClick={() => onPick(c.id)} className={cn("block w-full rounded-md px-2 py-1.5 text-left text-sm", c.id === active ? "bg-amber-50 text-amber-900" : "hover:bg-slate-50")}>
          <div className="truncate font-medium">{c.title}</div>
          <div className="text-[11px] text-slate-500">{c.status} · {c.items} items · by {c.created_by}</div>
        </button>
      ))}
    </div>
  );
}

function SessionList({ active, onPick, onNew, canApprove, reviewing, onReview }: { active: string | null; onPick: (id: string) => void; onNew: () => void;
  canApprove: boolean; reviewing: string | null; onReview: (id: string) => void }) {
  const sessions = useKmSessions();
  const qc = useQueryClient();
  const archive = useApiMutation((id: string) => api.del(`${KM}/sessions/${id}`), { invalidate: [["km", "sessions"]], success: "Conversation archived" });
  return (
    <aside className="hidden min-h-0 flex-col rounded-lg border bg-white xl:flex" aria-label="Knowledge sessions">
      <div className="flex items-center justify-between border-b px-3 py-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Conversations</span>
        <Button size="sm" variant="ghost" onClick={onNew} aria-label="New conversation"><MessageSquarePlus className="size-4" /></Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
        {(sessions.data ?? []).length === 0 && <p className="px-2 py-3 text-xs text-slate-500">No conversations yet.</p>}
        {(sessions.data ?? []).map((s) => (
          <div key={s.id} className={cn("group flex items-start gap-1 rounded-md px-2 py-1.5 text-sm", s.id === active ? "bg-violet-50 text-violet-900" : "hover:bg-slate-50")}>
            <button className="min-w-0 flex-1 text-left" onClick={() => onPick(s.id)}>
              <div className="truncate font-medium">{s.title}</div>
              <div className="text-[11px] text-slate-500">{s.updated_at ? timeAgo(s.updated_at) : ""}{s.state?.change_set_id ? " · change set" : ""}</div>
            </button>
            <button className="invisible mt-0.5 text-slate-400 hover:text-slate-700 group-hover:visible" title="Archive"
              onClick={() => archive.mutate(s.id, { onSuccess: () => { if (s.id === active) onNew(); qc.invalidateQueries({ queryKey: ["km"] }); } })}>
              <Archive className="size-3.5" />
            </button>
          </div>
        ))}
      </div>
      {canApprove && <ApprovalQueue active={reviewing} onPick={onReview} />}
    </aside>
  );
}

function WorkTrace({ m }: { m: KmMessage }) {
  const [open, setOpen] = React.useState(false);
  const steps = m.meta.steps ?? [];
  const trace = m.meta.trace ?? [];
  if (!steps.length) return null;
  return (
    <div className="mt-1.5 text-[11.5px] text-slate-500">
      <button className="inline-flex items-center gap-1 hover:text-slate-800" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        <Wrench className="size-3" /> How I worked this out: {steps.length} steps, {trace.length} tool calls{m.meta.ms ? `, ${(m.meta.ms / 1000).toFixed(1)}s` : ""}
      </button>
      {open && (
        <div className="mt-1 space-y-1 rounded-md border bg-slate-50 p-2" data-testid="work-trace">
          {m.meta.intent && (
            <p><span className="font-medium text-slate-700">Intent:</span> {m.meta.intent.operation} · {m.meta.intent.components.join(", ") || "no component"}
              {m.meta.intent.subject ? ` · "${m.meta.intent.subject}"` : ""}</p>
          )}
          <ol className="list-decimal space-y-0.5 pl-4">
            {steps.map((s, i) => <li key={i}><span className="font-medium text-slate-700">{s.title}</span>: {s.summary}</li>)}
          </ol>
          {trace.length > 0 && (
            <div className="flex flex-wrap gap-1 pt-1">
              {trace.map((t, i) => (
                <code key={i} className={cn("rounded px-1 py-0.5 text-[10.5px]", t.denied ? "bg-red-100 text-red-700" : "bg-white text-slate-600 ring-1 ring-slate-200")}>
                  {t.tool}{t.denied ? " (refused)" : ""}
                </code>
              ))}
            </div>
          )}
          {m.meta.llm && <p className="pt-1">Language model: {m.meta.llm.live ? `${m.meta.llm.provider} ${m.meta.llm.model}` : "none (deterministic rules)"}</p>}
        </div>
      )}
    </div>
  );
}

function ReviewPlan({ m, onSend }: { m: KmMessage; onSend: (t: string) => void }) {
  const r = m.meta.review;
  if (!r || !r.remediation_plan.length) return null;
  const tone: Record<string, string> = { high: "bg-red-50 text-red-700", medium: "bg-amber-50 text-amber-700", low: "bg-slate-100 text-slate-600" };
  return (
    <div className="mt-2 overflow-hidden rounded-lg border bg-white" data-testid="review-plan">
      <div className="border-b bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-700">Prioritised remediation plan · {r.changes_made} records changed</div>
      <ol className="divide-y text-[12.5px]">
        {r.remediation_plan.map((p) => (
          <li key={p.rank} className="flex items-start gap-2 px-3 py-2">
            <span className="w-5 shrink-0 text-right font-mono text-slate-400">{p.rank}</span>
            <span className={cn("shrink-0 rounded px-1.5 py-0.5 text-[10.5px] font-medium uppercase", tone[p.priority] ?? tone.low)}>{p.priority}</span>
            <div className="min-w-0 flex-1">
              <div className="text-slate-800"><span className="text-slate-500">{p.target.kind_label}</span> <span className="font-medium">{p.target.name}</span> <code className="text-[11px] text-slate-500">{p.target.key}</code></div>
              <div className="text-slate-600">{p.why}. <span className="text-slate-800">{p.action}</span></div>
            </div>
            <Button size="sm" variant="outline" className="h-6 shrink-0 px-2 text-[11px]" onClick={() => onSend(`Improve the existing ${p.target.kind_label.toLowerCase()} '${p.target.name}': ${p.action}`)}>Fix</Button>
          </li>
        ))}
      </ol>
    </div>
  );
}

function MessageView({ m, onSend, last }: { m: KmMessage; onSend: (t: string) => void; last: boolean }) {
  if (m.role === "user") {
    return (
      <div className="flex justify-end gap-2">
        <div className="max-w-[85%] whitespace-pre-wrap rounded-lg bg-violet-600 px-3 py-2 text-[13.5px] text-white">{m.content}</div>
        <User className="mt-1.5 size-4 shrink-0 text-slate-400" />
      </div>
    );
  }
  return (
    <div className="flex gap-2" data-testid="assistant-message">
      <Bot className="mt-1.5 size-4 shrink-0 text-violet-600" />
      <div className="min-w-0 flex-1">
        <div className={cn("prose-chat rounded-lg border bg-white px-3.5 py-2.5 text-[13.5px] text-slate-700", m.meta.status === "error" && "border-red-200 bg-red-50")}>
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
        </div>
        <ReviewPlan m={m} onSend={onSend} />
        {last && (m.meta.suggestions ?? []).length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Suggested actions">
            {(m.meta.suggestions ?? []).map((s) => (
              <Button key={s.label} size="sm" variant="outline" className="h-7 rounded-full text-xs" onClick={() => onSend(s.message)}>{s.label}</Button>
            ))}
          </div>
        )}
        <WorkTrace m={m} />
      </div>
    </div>
  );
}

function Conversation({ session, pending, sending, onSend }: { session: KmSession | undefined; pending: string | null; sending: boolean; onSend: (t: string) => void }) {
  const meta = useKmMeta();
  const [text, setText] = React.useState("");
  const end = React.useRef<HTMLDivElement>(null);
  const messages = session?.messages ?? [];
  React.useEffect(() => { end.current?.scrollIntoView?.({ block: "end" }); }, [messages.length, pending]);
  const send = (t: string) => { if (t.trim() && !sending) { onSend(t.trim()); setText(""); } };
  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant")?.id;
  return (
    <section className="flex h-[70vh] min-h-0 flex-col rounded-lg border bg-slate-50/60 lg:h-auto" aria-label="Conversation">
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {messages.length === 0 && !pending && (
          <EmptyState icon={<BrainCircuit className="size-8 text-violet-500" />} title="What knowledge do you want to work on?"
            description="Describe the outcome in your own words. I find what already exists across all seven knowledge components, ask what is missing, plan the changes, validate them and draft them for approval. I never publish on my own."
            action={
              <div className="mt-2 flex max-w-xl flex-wrap justify-center gap-1.5">
                {(meta.data?.starters ?? []).map((s) => <Button key={s} size="sm" variant="outline" className="h-auto whitespace-normal py-1.5 text-xs" onClick={() => send(s)}>{s}</Button>)}
              </div>
            } />
        )}
        {messages.map((m) => <MessageView key={m.id} m={m} onSend={send} last={m.id === lastAssistant && !pending} />)}
        {pending && (
          <>
            <div className="flex justify-end gap-2"><div className="max-w-[85%] whitespace-pre-wrap rounded-lg bg-violet-600/80 px-3 py-2 text-[13.5px] text-white">{pending}</div><User className="mt-1.5 size-4 text-slate-400" /></div>
            <div className="flex items-center gap-2 text-xs text-slate-500"><Spinner className="size-3.5" /> Searching the registry, planning and validating…</div>
          </>
        )}
        <div ref={end} />
      </div>
      <form className="flex gap-2 border-t bg-white p-2.5" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <Textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. Help me define what constitutes a critical application" aria-label="Message"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(text); } }} className="min-h-0 resize-none text-[13.5px]" />
        <Button type="submit" disabled={!text.trim() || sending} aria-label="Send"><Send className="size-4" /></Button>
      </form>
    </section>
  );
}

export default function KnowledgeManagerPage() {
  const qc = useQueryClient();
  const meta = useKmMeta();
  const [sessionId, setSessionId] = React.useState<string | null>(() => localStorage.getItem(LAST_SESSION));
  const session = useKmSession(sessionId);
  const [pending, setPending] = React.useState<string | null>(null);
  const [tab, setTab] = React.useState("plan");
  const [selected, setSelected] = React.useState<number | null>(null);
  const [reviewId, setReviewId] = React.useState<string | null>(null);
  const reviewed = useKmChangeSet(reviewId);
  const cs: KmChangeSet | null | undefined = reviewId ? reviewed.data : session.data?.change_set;

  React.useEffect(() => { if (session.error) { localStorage.removeItem(LAST_SESSION); setSessionId(null); } }, [session.error]);
  React.useEffect(() => { if (sessionId) localStorage.setItem(LAST_SESSION, sessionId); }, [sessionId]);
  React.useEffect(() => {
    if (cs && !cs.items.some((i) => i.id === selected)) setSelected(cs.items.find((i) => i.action === "create" || i.action === "update")?.id ?? cs.items[0]?.id ?? null);
  }, [cs, selected]);

  const turn = useApiMutation(async (message: string) => {
    let id = sessionId;
    if (!id) {
      id = (await api.post<KmSession>(`${KM}/sessions`, {})).id;
      setSessionId(id);
    }
    return api.post<KmTurn>(`${KM}/sessions/${id}/messages`, { message });
  }, {
    onSuccess: (r) => {
      setPending(null);
      qc.invalidateQueries({ queryKey: ["km", "session", r.session.id] });
      qc.invalidateQueries({ queryKey: ["km", "sessions"] });
      if (r.change_set) setTab(findingsOf(r.change_set).some((f) => f.severity === "error") ? "validation" : "plan");
    },
  });
  const send = (t: string) => { setReviewId(null); setPending(t); turn.mutate(t, { onError: () => setPending(null) }); };
  const refresh = () => { qc.invalidateQueries({ queryKey: ["km", "session", sessionId] }); qc.invalidateQueries({ queryKey: ["km", "change-set"] }); qc.invalidateQueries({ queryKey: ["km", "change-sets"] }); };
  const newSession = () => { setSessionId(null); setReviewId(null); localStorage.removeItem(LAST_SESSION); setSelected(null); };
  const pickSession = (id: string) => { setReviewId(null); setSessionId(id); };
  const review = (id: string) => { setReviewId(id); setTab("governance"); };
  const errors = findingsOf(cs).filter((f) => f.severity === "error").length;
  const actor = meta.data?.actor;

  return (
    <>
      <PageHeader icon={<BrainCircuit className="size-5" />} title="AI Knowledge Manager"
        description="Create, validate and govern security context, ontology, metrics, capabilities, playbooks, data access and agent policies through conversation. Drafts go through approval; nothing reaches the analysis agent until a person publishes it."
        actions={<div className="flex items-center gap-3">
          <Button size="sm" variant="outline" onClick={newSession}><MessageSquarePlus className="mr-1 size-3.5" /> New conversation</Button>
          {meta.data && <Badge variant="outline" className="text-[11px]" title={`Agent identity: ${meta.data.agent}`}>{meta.data.llm.live ? meta.data.llm.model : "deterministic mode"}</Badge>}
          <IdentityPicker />
        </div>} />
      <PageBody className="pb-4">
        {actor && !actor.can_author && (
          <p className="mb-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs text-amber-800">
            You are acting as <b>{actor.role}</b>: you can explore and review knowledge, but only an admin or SME can draft changes{actor.can_approve ? "; you can approve and publish change sets" : ""}.
          </p>
        )}
        <div className="grid min-h-[560px] grid-cols-1 gap-3 lg:h-[calc(100vh-190px)] lg:grid-cols-[minmax(0,1fr)_minmax(360px,440px)] xl:grid-cols-[220px_minmax(0,1fr)_minmax(380px,480px)]">
          <SessionList active={reviewId ? null : sessionId} onPick={pickSession} onNew={newSession} canApprove={!!actor?.can_approve} reviewing={reviewId} onReview={review} />
          <Conversation session={session.data} pending={pending} sending={turn.isPending} onSend={send} />
          <section className="flex min-h-0 flex-col rounded-lg border bg-white" aria-label="Change set">
            <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col">
              <TabsList className="m-2 grid grid-cols-4">
                <TabsTrigger value="plan">Change plan</TabsTrigger>
                <TabsTrigger value="preview">Preview</TabsTrigger>
                <TabsTrigger value="validation">Validation{errors ? <span className="ml-1 rounded-full bg-red-600 px-1.5 text-[10px] text-white">{errors}</span> : null}</TabsTrigger>
                <TabsTrigger value="governance">Governance</TabsTrigger>
              </TabsList>
              <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
                {reviewId && cs && <p className="mb-2 rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-800">Reviewing {cs.id} from {cs.created_by}'s conversation.</p>}
                {!cs ? (
                  <p className="px-1 py-6 text-center text-sm text-slate-500">
                    {session.data?.change_sets?.length ? "This conversation's last change set is closed." : "When a request needs changes, the dependency-aware plan, record previews, validation and approval status appear here."}
                  </p>
                ) : (
                  <>
                    <TabsContent value="plan"><ChangePlanPanel cs={cs} onSelect={(id) => { setSelected(id); setTab("preview"); }} /></TabsContent>
                    <TabsContent value="preview"><PreviewPanel cs={cs} itemId={selected} onSelect={setSelected} onChanged={refresh} canEdit={!!actor?.can_author} /></TabsContent>
                    <TabsContent value="validation"><ValidationPanel cs={cs} onSend={send} onSelect={(id) => { setSelected(id); setTab("preview"); }} /></TabsContent>
                    <TabsContent value="governance"><GovernancePanel cs={cs} onChanged={refresh} actor={actor} /></TabsContent>
                  </>
                )}
              </div>
            </Tabs>
          </section>
        </div>
      </PageBody>
    </>
  );
}
