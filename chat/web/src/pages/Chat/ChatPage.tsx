import * as React from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Crosshair, MessageSquarePlus, Radar, Send, Square, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { api, streamPost } from "@shared/services/api";
import { useConversations, useDomains } from "@shared/hooks/queries";
import type { ChatMessage, Conversation, MessageMeta, PromptItem } from "@shared/types";
import { Button, NativeSelect, Textarea, Tip } from "@shared/components/ui";
import { cn, timeAgo } from "@shared/lib/utils";
import { AssistantMessage, LiveProgress, type LiveState, emptyLive, reduceLive } from "./parts";
import { BranchBar } from "@shared/components/investigation/SignalDrilldown";
import type { SignalBranch } from "@shared/types";
import { PromptLauncher } from "@shared/components/prompts/PromptLauncher";
import { resolvePromptText } from "@shared/lib/prompts";

export default function ChatPage() {
  const { conversationId } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const convs = useConversations();
  const domains = useDomains();
  const [domain, setDomain] = React.useState("all");
  const [input, setInput] = React.useState("");
  const [pending, setPending] = React.useState<string | null>(null);
  const [live, setLive] = React.useState<LiveState | null>(null);
  const abortRef = React.useRef<AbortController | null>(null);
  const bottomRef = React.useRef<HTMLDivElement>(null);

  const conv = useQuery({
    queryKey: ["conversation", conversationId],
    queryFn: () => api.get<Conversation>(`/api/chat/conversations/${conversationId}`),
    enabled: !!conversationId,
  });
  const messages: ChatMessage[] = conv.data?.messages ?? [];
  const busy = !!live;

  const lastMsgRef = React.useRef<HTMLDivElement>(null);
  // While streaming, follow the progress; when an answer lands, show it from its start.
  React.useEffect(() => {
    if (live || pending) bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [live?.tokens.length, live?.nodes.length, pending]);
  React.useEffect(() => {
    if (!live) lastMsgRef.current?.scrollIntoView({ block: "start" });
  }, [messages.length, conversationId]);

  async function ensureConversation(): Promise<string> {
    if (conversationId) return conversationId;
    const c = await api.post<Conversation>("/api/chat/conversations", { domain_hint: domain === "all" ? null : domain });
    qc.invalidateQueries({ queryKey: ["conversations"] });
    nav(`/chat/${c.id}`, { replace: true });
    return c.id;
  }

  async function runStream(path: string, body: unknown, userText: string | null, cid: string) {
    setPending(userText);
    setLive(emptyLive());
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      await streamPost(
        path,
        body,
        (event, data) => {
          if (event === "error") toast.error(data?.message ?? "Investigation failed");
          setLive((s) => (s ? reduceLive(s, event, data) : s));
        },
        ctrl.signal,
      );
    } catch (e: any) {
      if (e?.name !== "AbortError") toast.error(e?.message ?? "Request failed");
    } finally {
      abortRef.current = null;
      await qc.invalidateQueries({ queryKey: ["conversation", cid] });
      qc.invalidateQueries({ queryKey: ["conversations"] });
      qc.invalidateQueries({ queryKey: ["investigations"] });
      setPending(null);
      setLive(null);
    }
  }

  async function send(text?: string, signalId?: string | null) {
    const content = (text ?? input).trim();
    if (!content || busy) return;
    setInput("");
    const cid = await ensureConversation();
    // a selected investigation branch, or an explicit Investigate action, names the signal the question is about
    const sid = signalId ?? (text === undefined ? branchSignal : null);
    await runStream(`/api/chat/conversations/${cid}/messages`, { content, domain, fresh: scopeCleared, ...(sid ? { signal_id: sid } : {}) }, content, cid);
  }

  function investigate(signalId: string, title: string) {
    setBranchSignal(signalId);
    send(`Investigate “${title}”`, signalId);
  }

  /** A Prompt Library prompt goes through the same chat workflow as a typed question (POST /api/prompts/{id}/execute). */
  async function runPrompt(prompt: PromptItem, variables: Record<string, string>) {
    if (busy) return;
    const cid = await ensureConversation();
    await runStream(`/api/prompts/${prompt.id}/execute`, { conversation_id: cid, variables, domain }, resolvePromptText(prompt, variables), cid);
    qc.invalidateQueries({ queryKey: ["prompts", "library"] });
  }

  async function discovery() {
    if (busy) return;
    const cid = await ensureConversation();
    const d = domain === "all" ? "all" : domain;
    await runStream("/api/investigations/discovery", { domain: d, conversation_id: cid }, `[Autonomous discovery] ${d === "all" ? "all domains" : d.replace("_", " ")}`, cid);
  }

  async function approve(investigationId: string, approved: boolean) {
    if (!conversationId) return;
    await runStream(`/api/investigations/${investigationId}/resume`, { approved }, null, conversationId);
  }

  async function remove(id: string) {
    await api.del(`/api/chat/conversations/${id}`);
    qc.invalidateQueries({ queryKey: ["conversations"] });
    if (id === conversationId) nav("/chat");
  }

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  // the investigation branches: the latest answer carries them; otherwise they are read for the conversation
  const metaBranches = [...messages].reverse().find((m) => m.meta?.branches)?.meta?.branches;
  const branchQ = useQuery({
    queryKey: ["branches", conversationId, messages.length],
    queryFn: () => api.get<SignalBranch[]>(`/api/chat/conversations/${conversationId}/branches`),
    enabled: !!conversationId && !metaBranches,
  });
  const branches = metaBranches ?? branchQ.data ?? [];
  const [branchSignal, setBranchSignal] = React.useState<string | null>(null);
  React.useEffect(() => setBranchSignal(null), [conversationId]);
  // the records the latest answer returned: follow-ups ("analyze these", "only the overdue ones") apply to them until cleared
  const workingSet = lastAssistant?.meta?.focus?.entity_type === "records" ? lastAssistant.meta.focus : null;
  const [clearedFor, setClearedFor] = React.useState<string | null>(null);
  const scopeCleared = !!workingSet && clearedFor === lastAssistant?.id;

  return (
    <div className="flex h-full">
      {/* conversation history */}
      <div className="flex w-64 shrink-0 flex-col border-r bg-white">
        <div className="p-3">
          <Button className="w-full" onClick={() => nav("/chat")} variant="outline">
            <MessageSquarePlus /> New conversation
          </Button>
        </div>
        <div className="flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
          {(convs.data ?? []).map((c) => (
            <div
              key={c.id}
              className={cn(
                "group flex cursor-pointer items-start gap-2 rounded-md px-2.5 py-2 text-[13px] hover:bg-slate-50",
                c.id === conversationId && "bg-blue-50 hover:bg-blue-50",
              )}
              onClick={() => nav(`/chat/${c.id}`)}
            >
              <div className="min-w-0 flex-1">
                <div className="truncate text-slate-800">{c.title}</div>
                <div className="text-[11px] text-muted-foreground">{timeAgo(c.updated_at ?? c.created_at)}</div>
              </div>
              <button
                className="invisible rounded p-1 text-slate-400 hover:text-red-600 group-hover:visible"
                onClick={(e) => {
                  e.stopPropagation();
                  remove(c.id);
                }}
                aria-label="Delete conversation"
              >
                <Trash2 className="size-3.5" />
              </button>
            </div>
          ))}
          {convs.data?.length === 0 && <p className="px-2 py-4 text-xs text-muted-foreground">No conversations yet.</p>}
        </div>
      </div>

      {/* main */}
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-3 border-b bg-white px-5 py-2.5">
          <div className="min-w-0 flex-1 truncate text-[14px] font-semibold text-slate-800">{conv.data?.title ?? "Security intelligence chat"}</div>
          <NativeSelect value={domain} onChange={(e) => setDomain(e.target.value)} className="w-56" aria-label="Domain">
            <option value="all">All domains (auto-detect)</option>
            {(domains.data ?? []).map((d) => (
              <option key={d.key} value={d.key}>
                {d.name}
              </option>
            ))}
          </NativeSelect>
          <Tip content="Let the agent analyse all data in the selected domain and surface the top signals">
            <Button variant="secondary" onClick={discovery} disabled={busy}>
              <Radar /> Autonomous discovery
            </Button>
          </Tip>
        </div>

        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-4xl space-y-5 px-5 py-6">
            {!conversationId && !pending && (
              <div className="pt-10 text-center">
                <div className="mx-auto grid size-12 place-items-center rounded-xl bg-blue-600 text-white">
                  <Bot className="size-6" />
                </div>
                <h2 className="mt-3 text-lg font-semibold text-slate-900">Ask about your security posture</h2>
                <p className="mx-auto mt-1 max-w-xl text-[13px] text-muted-foreground">
                  The agent maps your question to the ontology, runs governed analytical capabilities and playbooks, compares against baselines and returns
                  evidence-backed findings.
                </p>
                <PromptLauncher onRun={runPrompt} disabled={busy} />
              </div>
            )}

            {messages.map((m, idx) =>
              m.role === "user" ? (
                <div key={m.id} ref={idx === messages.length - 2 ? lastMsgRef : undefined}>
                  <UserBubble text={m.content} prompt={(m.meta as any)?.prompt} />
                </div>
              ) : (
                <AssistantMessage
                  key={m.id}
                  message={m}
                  busy={busy}
                  isLast={m.id === lastAssistant?.id}
                  onFollowUp={(q) => send(q)}
                  onApprove={(id, ok) => approve(id, ok)}
                  onInvestigate={investigate}
                />
              ),
            )}
            {pending && <UserBubble text={pending} />}
            {live && <LiveProgress live={live} />}
            <div ref={bottomRef} />
          </div>
        </div>

        <div className="border-t bg-white px-5 py-3">
          <BranchBar branches={branches} activeId={branchSignal} onSelect={setBranchSignal} />
          {workingSet && (
            <div className="mx-auto mb-2 flex max-w-4xl items-center gap-2 text-[12px]" data-testid="working-set">
              <Crosshair className={cn("size-3.5", scopeCleared ? "text-slate-400" : "text-blue-600")} />
              {scopeCleared ? (
                <>
                  <span className="text-slate-500">Next question starts fresh, across all data.</span>
                  <button className="text-blue-700 hover:underline" onClick={() => setClearedFor(null)}>Keep working on {workingSet.label ?? "the previous records"}</button>
                </>
              ) : (
                <>
                  <span className="text-slate-600">
                    Follow-ups apply to <b className="font-medium text-slate-800">{workingSet.label ?? "the previous records"}</b>
                    {workingSet.title ? <span className="text-slate-500"> · {workingSet.title}</span> : null}
                  </span>
                  <button aria-label="Clear working set" className="ml-1 inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-slate-500 hover:bg-slate-50" onClick={() => setClearedFor(lastAssistant!.id)}>
                    <X className="size-3" /> Clear
                  </button>
                </>
              )}
            </div>
          )}
          <div className="mx-auto flex max-w-4xl items-end gap-2">
            <Textarea
              rows={2}
              value={input}
              placeholder="Ask a security question, e.g. “Which vendors supporting critical services are deteriorating?”"
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }}
              className="resize-none"
            />
            {busy ? (
              <Button variant="outline" size="lg" onClick={() => abortRef.current?.abort()}>
                <Square /> Stop
              </Button>
            ) : (
              <Button size="lg" onClick={() => send()} disabled={!input.trim()}>
                <Send /> Send
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function UserBubble({ text, prompt }: { text: string; prompt?: { title: string; version: number } }) {
  return (
    <div className="flex flex-col items-end gap-1">
      <div className="max-w-[80%] rounded-2xl rounded-br-md bg-blue-600 px-4 py-2.5 text-[13.5px] text-white">{text}</div>
      {prompt && (
        <span className="text-[11px] text-muted-foreground">
          From the prompt library: {prompt.title} · v{prompt.version}
        </span>
      )}
    </div>
  );
}

export type { MessageMeta };
