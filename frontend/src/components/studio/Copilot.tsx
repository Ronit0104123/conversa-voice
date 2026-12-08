"use client";

import { ArrowUp, Bot, Check, LoaderCircle, Sparkles, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useStudio } from "./StudioShell";

type Action = { type: "created" | "updated"; agent_id: string; agent_name: string; version: number; summary: string; changed: string[] };
type Msg = { role: "user" | "assistant"; content: string; actions?: Action[] };
type Reply = { reply: string; actions: Action[]; agent_id: string | null };

/** Fired after the Copilot changes an agent, so an open editor can reload it. */
export const AGENT_UPDATED_EVENT = "conversa:agent-updated";

const STARTERS = [
  "Build a receptionist for my salon that books appointments in Hindi and English",
  "Make a support agent for an online shoe store that answers return questions",
  "Create a restaurant agent that takes table reservations",
];
const EDIT_STARTERS = [
  "Make this agent ignore short “mm-hmm” interruptions",
  "Switch to a calm male voice",
  "Make replies shorter and friendlier",
];

/** Light formatting for the model's replies: **bold**, `code` and "- " bullets. */
function Rich({ text }: { text: string }) {
  return (
    <div className="space-y-1.5">
      {text.split("\n").filter((l) => l.trim()).map((line, i) => {
        const bullet = /^\s*[-*•]\s+/.test(line);
        const body = line.replace(/^\s*[-*•]\s+/, "");
        const parts = body.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((p, j) =>
          p.startsWith("**") ? (
            <strong key={j} className="font-semibold text-ink">
              {p.slice(2, -2)}
            </strong>
          ) : p.startsWith("`") ? (
            <code key={j} className="rounded bg-line-2 px-1 font-mono text-[12px]">
              {p.slice(1, -1)}
            </code>
          ) : (
            <span key={j}>{p}</span>
          ),
        );
        return bullet ? (
          <p key={i} className="flex gap-2 pl-1">
            <span className="text-faint">•</span>
            <span>{parts}</span>
          </p>
        ) : (
          <p key={i}>{parts}</p>
        );
      })}
    </div>
  );
}

/**
 * With an agent open the Copilot works only on that agent, and the server keeps
 * its conversation: it is loaded here and stays until the user clears it. The
 * parent remounts this component (by key) when the open agent changes.
 */
export function Copilot({ agentId, onClose }: { agentId: string | null; onClose: () => void }) {
  const { handleError, navigate, readOnly } = useStudio();
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(Boolean(agentId) && !readOnly);
  const [confirmClear, setConfirmClear] = useState(false);
  const [error, setError] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const chatPath = agentId ? `/api/agents/${encodeURIComponent(agentId)}/copilot` : null;

  useEffect(() => {
    if (!chatPath || readOnly) return;
    const abort = new AbortController();
    api<{ messages: Msg[] }>(chatPath, { signal: abort.signal })
      .then((res) => {
        setMessages(res.messages);
        setLoading(false);
      })
      .catch((e) => {
        if (abort.signal.aborted) return;
        setError(handleError(e));
        setLoading(false);
      });
    return () => abort.abort();
  }, [chatPath, readOnly, handleError]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  const send = async (text: string) => {
    const content = text.trim();
    if (!content || busy || loading) return;
    setConfirmClear(false);
    const history: Msg[] = [...messages, { role: "user", content }];
    setMessages(history);
    setInput("");
    setBusy(true);
    setError("");
    try {
      const res = await api<Reply>("/api/copilot", {
        method: "POST",
        // With an agent open the server replays its saved chat; otherwise the history travels with the request.
        body: { agent_id: agentId, messages: (agentId ? history.slice(-1) : history.slice(-20)).map(({ role, content }) => ({ role, content })) },
      });
      setMessages([...history, { role: "assistant", content: res.reply, actions: res.actions }]);
      for (const id of new Set(res.actions.map((a) => a.agent_id))) {
        window.dispatchEvent(new CustomEvent(AGENT_UPDATED_EVENT, { detail: { agentId: id } }));
      }
    } catch (e) {
      setError(handleError(e));
      setMessages(history);
    } finally {
      setBusy(false);
    }
  };

  const clear = async () => {
    if (!confirmClear) return setConfirmClear(true);
    setConfirmClear(false);
    setError("");
    try {
      if (chatPath) await api(chatPath, { method: "DELETE" });
      setMessages([]);
    } catch (e) {
      setError(handleError(e));
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    send(input);
  };

  return (
    <aside
      aria-label="Copilot"
      className="fixed inset-y-0 right-0 z-50 flex w-full max-w-[440px] flex-col border-l border-line bg-white shadow-[0_0_40px_rgba(11,18,32,0.12)]"
    >
      <div className="flex items-center justify-between border-b border-line px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="grid size-7 place-items-center rounded-lg bg-ink text-white">
            <Sparkles size={14} />
          </span>
          <div>
            <p className="text-[14px] font-semibold text-ink">Copilot</p>
            <p className="text-[11.5px] text-muted">{agentId ? "Works only on the open agent" : "Describe the agent you want"}</p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          {messages.length && !busy && !readOnly ? (
            <button
              type="button"
              onClick={clear}
              onBlur={() => setConfirmClear(false)}
              title={agentId ? "Delete this agent's saved Copilot conversation" : "Clear this conversation"}
              className={cn(
                "flex h-8 items-center gap-1.5 rounded-lg px-2 text-[12.5px] text-muted hover:bg-wash hover:text-ink",
                confirmClear && "bg-coral-500/10 text-coral-500 hover:bg-coral-500/10 hover:text-coral-500",
              )}
            >
              <Trash2 size={14} /> {confirmClear ? "Clear for good?" : "Clear chat"}
            </button>
          ) : null}
          <button type="button" onClick={onClose} className="grid size-8 place-items-center rounded-lg text-muted hover:bg-wash hover:text-ink" aria-label="Close Copilot">
            <X size={16} />
          </button>
        </div>
      </div>

      <div ref={scroller} className="scrollbar-thin flex-1 space-y-3 overflow-y-auto px-4 py-4">
        {loading ? (
          <p className="flex items-center gap-2 pt-4 text-[13px] text-muted">
            <LoaderCircle size={14} className="animate-spin" /> Loading this agent&apos;s conversation…
          </p>
        ) : messages.length === 0 ? (
          <div className="pt-4">
            <p className="text-[14px] leading-relaxed text-muted">
              Tell me what your agent should do, in plain words. I&apos;ll pick the models, write the prompt, set the
              turn-taking and attach tools, then explain what I did. Every change is saved as a new version you can
              review in the editor.
              {agentId ? " Here I only touch this agent, and I keep our conversation about it until you clear it." : ""}
            </p>
            <p className="mt-5 text-[12px] font-medium text-faint">Try</p>
            <div className="mt-2 space-y-1.5">
              {(agentId ? EDIT_STARTERS : STARTERS).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => send(s)}
                  disabled={readOnly}
                  className="block w-full rounded-xl border border-line px-3 py-2 text-left text-[13.5px] text-ink-2 hover:border-ink/30 disabled:opacity-50"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m, i) =>
            m.role === "user" ? (
              <div key={i} className="flex justify-end">
                <p className="max-w-[85%] rounded-2xl rounded-br-md bg-ink px-3.5 py-2 text-[13.5px] leading-[1.5] text-white">{m.content}</p>
              </div>
            ) : (
              <div key={i} className="space-y-2">
                <div className="flex gap-2">
                  <span className="mt-0.5 grid size-6 shrink-0 place-items-center rounded-md bg-line-2 text-ink-2">
                    <Bot size={13} />
                  </span>
                  <div className="min-w-0 text-[13.5px] leading-[1.55] text-ink-2">
                    <Rich text={m.content} />
                  </div>
                </div>
                {m.actions?.length ? (
                  <div className="ml-8 space-y-1.5">
                    {m.actions.map((a, j) => (
                      <div key={j} className="rounded-xl border border-brand-200 bg-brand-50/50 px-3 py-2">
                        <p className="flex items-center gap-1.5 text-[12.5px] font-medium text-brand-800">
                          <Check size={13} /> {a.type === "created" ? "Created" : "Saved"} {a.agent_name} · v{a.version}
                        </p>
                        <p className="mt-0.5 text-[12px] text-muted">{a.summary}</p>
                        {a.agent_id !== agentId ? (
                          <button
                            type="button"
                            onClick={() => navigate(`/studio/agents/${encodeURIComponent(a.agent_id)}`)}
                            className="mt-1 text-[12.5px] font-medium text-brand-700 hover:underline"
                          >
                            Open agent →
                          </button>
                        ) : null}
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ),
          )
        )}
        {busy ? (
          <p className="flex items-center gap-2 pl-8 text-[13px] text-muted">
            <LoaderCircle size={14} className="animate-spin" /> Working on it…
          </p>
        ) : null}
        {error ? <p className="pl-8 text-[13px] text-coral-500">{error}</p> : null}
      </div>

      <form onSubmit={submit} className="border-t border-line p-3">
        {readOnly ? (
          <p className="px-1 pb-2 text-[12.5px] text-muted">The Copilot edits agents, so it needs the admin token.</p>
        ) : null}
        <div className="flex items-end gap-2 rounded-xl border border-line bg-white p-1.5 focus-within:border-ink/40">
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send(input);
              }
            }}
            rows={2}
            maxLength={4000}
            disabled={readOnly}
            placeholder={agentId ? "What should change about this agent?" : "Describe the agent you want…"}
            aria-label="Message the Copilot"
            className="max-h-40 min-h-[44px] flex-1 resize-none bg-transparent px-2 py-1.5 text-[14px] text-ink outline-none"
          />
          <button
            type="submit"
            disabled={busy || loading || !input.trim() || readOnly}
            className={cn("grid size-9 shrink-0 place-items-center rounded-lg bg-ink text-white disabled:opacity-40")}
            aria-label="Send"
          >
            {busy ? <LoaderCircle size={15} className="animate-spin" /> : <ArrowUp size={16} />}
          </button>
        </div>
      </form>
    </aside>
  );
}
