"use client";

import { Download, RefreshCw, Undo2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, downloadFile, errorMessage } from "@/lib/api";
import type { AgentSummary, CallLabel, DatasetSummary, LabelAnswer, ReviewItem, ReviewQueue as Queue } from "@/lib/types";
import { cn } from "@/lib/utils";
import { ClipButton } from "../calls/ClipButton";
import { ANSWER_LABEL, ENDPOINT_FLAGS, FLAG_LABEL, TRANSCRIPT_FLAGS } from "../flags";
import { timeAgo } from "../format";
import { GuardedLink, useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, SelectInput, Skeleton, TextInput } from "../ui";

// What Smart Turn hears: the turn from just before the speech began, at most
// the last 8 s, up to the moment it decided (pipecat base_smart_turn.py).
const MODEL_WINDOW_SECS = 8;
const PRE_SPEECH_SECS = 0.5;

const QUESTION: Partial<Record<ReviewItem["flag"]["type"], string>> = {
  cut_off: "When the agent took the turn, had the caller finished?",
  late_end: "At the first pause, had the caller finished?",
  talked_over: "Did the agent really talk over the caller?",
  missed_speech: "What did the caller say?",
  caller_correction: "What did the caller really say in this turn?",
  agent_asked_again: "What did the caller say before the agent asked again?",
};

const key = (i: ReviewItem) => `${i.call_id}:${i.flag.turn}:${i.flag.type}`;

function Answer({ children, onClick, busy, tone = "secondary" }: { children: React.ReactNode; onClick: () => void; busy: boolean; tone?: "primary" | "secondary" | "ghost" }) {
  return (
    <button type="button" onClick={onClick} disabled={busy} className={cn(buttonClass[tone], "h-8 px-3 text-[13px]")}>
      {children}
    </button>
  );
}

function TranscriptAnswer({ item, busy, onAnswer }: { item: ReviewItem; busy: boolean; onAnswer: (a: LabelAnswer, text?: string) => void }) {
  const heard = item.flag.heard ?? item.text;
  // Start from the second listen's version when there is one: usually closer.
  const [text, setText] = useState(item.flag.second ?? heard);
  const changed = text.trim() && text.trim() !== heard.trim();
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (changed) onAnswer("corrected", text);
      }}
    >
      <TextInput
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Type what the caller said"
        aria-label="What the caller said"
        className="min-w-[240px] flex-1"
      />
      <Answer tone="primary" busy={busy || !changed} onClick={() => onAnswer("corrected", text)}>
        Save correction
      </Answer>
      <Answer busy={busy} onClick={() => onAnswer("dismissed")}>
        {item.flag.type === "missed_speech" ? "No real speech" : "Transcript was right"}
      </Answer>
    </form>
  );
}

function ReviewCard({
  item,
  agentName,
  answered,
  onAnswer,
  onUndo,
}: {
  item: ReviewItem;
  agentName: string;
  answered: CallLabel | null;
  onAnswer: (a: LabelAnswer, text?: string) => Promise<void>;
  onUndo: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { flag } = item;
  const run = (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    fn()
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setBusy(false));
  };

  if (answered) {
    return (
      <li className="flex items-center gap-2 rounded-xl border border-line-2 bg-wash px-4 py-2.5 text-[13px] text-muted">
        <Badge>{FLAG_LABEL[flag.type]}</Badge>
        <span className="min-w-0 flex-1 truncate">
          {ANSWER_LABEL[answered.answer]}
          {answered.transcript ? `: “${answered.transcript}”` : ""}
        </span>
        <button type="button" disabled={busy} onClick={() => run(onUndo)} className={cn(buttonClass.ghost, "h-7 px-2 text-[12px]")}>
          <Undo2 size={12} /> Undo
        </button>
      </li>
    );
  }

  const endpoint = ENDPOINT_FLAGS.includes(flag.type);
  const heardTo = item.heard_until ?? item.decision_at;
  const heardFrom = heardTo !== null ? Math.max((item.speech_start ?? 0) - PRE_SPEECH_SECS, heardTo - MODEL_WINDOW_SECS) : null;
  return (
    <li className="rounded-xl border border-line bg-white p-4">
      <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-muted">
        <Badge tone={endpoint ? "danger" : "warn"}>{FLAG_LABEL[flag.type]}</Badge>
        <span className="text-ink-2">{agentName}</span>
        {item.agent_version ? <span className="font-mono text-[11.5px] text-faint">v{item.agent_version}</span> : null}
        <span className="text-faint">· turn {flag.turn + 1} · {timeAgo(item.started_at)}</span>
        <GuardedLink
          href={`/studio/calls?call=${encodeURIComponent(item.call_id)}${item.agent_id ? `&agent=${encodeURIComponent(item.agent_id)}` : ""}`}
          className="ml-auto text-[12px] text-brand-700 hover:underline"
        >
          Open call
        </GuardedLink>
      </div>
      <p className="mt-2 text-[13px] text-muted">{flag.detail}</p>
      <div className="mt-2 space-y-1 text-[13.5px] text-ink">
        <p>
          <span className="mr-1.5 text-[12px] text-faint">Heard</span>
          {(flag.heard ?? item.text) || <span className="text-faint">(no transcript)</span>}
        </p>
        {flag.second !== undefined ? (
          <p>
            <span className="mr-1.5 text-[12px] text-faint">Second listen</span>
            {flag.second || <span className="text-faint">(heard nothing)</span>}
          </p>
        ) : null}
        {flag.type === "agent_asked_again" && item.reply_text ? (
          <p>
            <span className="mr-1.5 text-[12px] text-faint">Agent</span>
            {item.reply_text}
          </p>
        ) : null}
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        <ClipButton callId={item.call_id} start={flag.span[0]} end={flag.span[1]} label="Play turn" />
        {endpoint && heardFrom !== null && heardTo !== null ? (
          <ClipButton
            callId={item.call_id}
            start={heardFrom}
            end={heardTo}
            channel="caller"
            label="What Smart Turn heard"
            title="The caller's audio up to the moment the turn was decided"
          />
        ) : null}
      </div>
      <p className="mt-3 text-[13px] font-medium text-ink">{QUESTION[flag.type]}</p>
      <div className="mt-2">
        {endpoint ? (
          <div className="flex flex-wrap gap-2">
            <Answer busy={busy} onClick={() => run(() => onAnswer("incomplete"))}>Not finished</Answer>
            <Answer busy={busy} onClick={() => run(() => onAnswer("complete"))}>Finished</Answer>
            <Answer tone="ghost" busy={busy} onClick={() => run(() => onAnswer("unsure"))}>Can&apos;t tell</Answer>
          </div>
        ) : TRANSCRIPT_FLAGS.includes(flag.type) ? (
          <TranscriptAnswer item={item} busy={busy} onAnswer={(a, text) => run(() => onAnswer(a, text))} />
        ) : (
          <div className="flex flex-wrap gap-2">
            <Answer busy={busy} onClick={() => run(() => onAnswer("confirmed"))}>Yes</Answer>
            <Answer busy={busy} onClick={() => run(() => onAnswer("dismissed"))}>No, it was fine</Answer>
          </div>
        )}
      </div>
      {error ? <ErrorNote className="mt-2">{error}</ErrorNote> : null}
    </li>
  );
}

/** Download what the answers add up to: Smart Turn examples and ASR test cases. */
function Datasets({ agentId, version }: { agentId: string | null; version: number }) {
  const [summary, setSummary] = useState<DatasetSummary | null>(null);
  const [auto, setAuto] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const q = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : "";
    api<DatasetSummary>(`/api/datasets${q}`)
      .then(setSummary)
      .catch(() => setSummary(null));
  }, [agentId, version]);

  const download = (kind: "smart-turn" | "asr") => {
    const q = new URLSearchParams();
    if (agentId) q.set("agent_id", agentId);
    if (kind === "smart-turn" && auto) q.set("include_auto", "true");
    setBusy(kind);
    setError(null);
    downloadFile(`/api/datasets/${kind}.zip?${q}`, `conversa-${kind}.zip`)
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setBusy(null));
  };

  const st = summary?.smart_turn;
  return (
    <section className="mt-5 rounded-xl border border-line bg-white p-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <h2 className="text-[13px] font-semibold text-ink">Smart Turn training set</h2>
          <p className="mt-1 text-[12.5px] text-muted">
            {st ? `${st.review} reviewed turn ends (${st.incomplete} not finished, ${st.complete} finished).` : "Reviewed turn ends."} Caller
            audio up to each decision, in the smart-turn training format.
          </p>
          <label className="mt-2 flex items-center gap-2 text-[12.5px] text-ink-2">
            <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} className="accent-brand-600" />
            Also add turns the model got right
          </label>
          <button type="button" onClick={() => download("smart-turn")} disabled={busy !== null} className={cn(buttonClass.secondary, "mt-2 h-8 px-3 text-[13px]")}>
            <Download size={13} /> {busy === "smart-turn" ? "Preparing…" : "Download .zip"}
          </button>
        </div>
        <div>
          <h2 className="text-[13px] font-semibold text-ink">Speech recognition test set</h2>
          <p className="mt-1 text-[12.5px] text-muted">
            {summary ? `${summary.asr.cases} turns, ${summary.asr.corrected} with corrected transcripts.` : "Reviewed transcripts."} Each
            has the caller&apos;s audio, what was heard and what was said.
          </p>
          <button type="button" onClick={() => download("asr")} disabled={busy !== null} className={cn(buttonClass.secondary, "mt-2 h-8 px-3 text-[13px]")}>
            <Download size={13} /> {busy === "asr" ? "Preparing…" : "Download .zip"}
          </button>
        </div>
      </div>
      {error ? <ErrorNote className="mt-3">{error}</ErrorNote> : null}
    </section>
  );
}

export function ReviewQueue() {
  const { handleError } = useStudio();
  const [agentId, setAgentId] = useState<string | null>(null);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [answered, setAnswered] = useState<Record<string, CallLabel>>({});
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api<{ agents: AgentSummary[] }>("/api/agents")
      .then((r) => setAgents(r.agents))
      .catch(() => {});
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const q = new URLSearchParams({ limit: "30" });
      if (agentId) q.set("agent_id", agentId);
      setQueue(await api<Queue>(`/api/review?${q}`));
      setAnswered({});
      setError(null);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setLoading(false);
    }
  }, [agentId, handleError]);

  useEffect(() => {
    const id = setTimeout(load, 0);
    return () => clearTimeout(id);
  }, [load]);

  const names = useMemo(() => Object.fromEntries(agents.map((a) => [a.id, a.name])), [agents]);
  const answeredCount = Object.keys(answered).length;
  const totals = useMemo(() => {
    const t: Partial<Record<LabelAnswer, number>> = { ...(queue?.answers ?? {}) };
    for (const l of Object.values(answered)) t[l.answer] = (t[l.answer] ?? 0) + 1;
    return t;
  }, [queue, answered]);

  const answer = async (item: ReviewItem, a: LabelAnswer, transcript?: string) => {
    const r = await api<{ label: CallLabel }>(`/api/calls/${encodeURIComponent(item.call_id)}/labels`, {
      method: "PUT",
      body: { turn: item.flag.turn, flag: item.flag.type, answer: a, transcript },
    });
    setAnswered((m) => ({ ...m, [key(item)]: r.label }));
  };

  const undo = async (item: ReviewItem) => {
    const q = new URLSearchParams({ turn: String(item.flag.turn), flag: item.flag.type });
    await api(`/api/calls/${encodeURIComponent(item.call_id)}/labels?${q}`, { method: "DELETE" });
    setAnswered((m) => {
      const next = { ...m };
      delete next[key(item)];
      return next;
    });
  };

  const waiting = queue ? Math.max(queue.pending - answeredCount, 0) : null;
  const endpointLabels = (totals.complete ?? 0) + (totals.incomplete ?? 0);

  return (
    <main className="mx-auto max-w-[960px] px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-ink">Review</h1>
          <p className="mt-1 max-w-[620px] text-[14px] text-muted">
            Listen to turns the flags caught and say what really happened. Your answers train turn detection and test
            speech recognition.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="review-agent" className="sr-only">
            Filter by agent
          </label>
          <div className="w-[220px] max-w-[60vw]">
            <SelectInput id="review-agent" value={agentId ?? ""} onChange={(e) => setAgentId(e.target.value || null)}>
              <option value="">All agents</option>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </SelectInput>
          </div>
          <button type="button" onClick={load} disabled={loading} className={cn(buttonClass.secondary, "w-9 px-0")} aria-label="Refresh">
            <RefreshCw size={14} className={cn(loading && "animate-spin")} />
          </button>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-muted">
        <span>
          <span className="font-semibold text-ink">{waiting ?? "–"}</span> waiting
        </span>
        <span>
          <span className="font-semibold text-ink">{endpointLabels}</span> turn-end labels
          {endpointLabels ? ` (${totals.incomplete ?? 0} not finished, ${totals.complete ?? 0} finished)` : ""}
        </span>
        <span>
          <span className="font-semibold text-ink">{totals.corrected ?? 0}</span> transcript corrections
        </span>
      </div>

      {error ? <ErrorNote className="mt-4">{error}</ErrorNote> : null}

      <Datasets agentId={agentId} version={answeredCount} />

      {!queue ? (
        <div className="mt-5 space-y-3">
          <Skeleton className="h-40" />
          <Skeleton className="h-40" />
        </div>
      ) : queue.items.length === 0 ? (
        <p className="mt-8 rounded-xl border border-dashed border-line px-4 py-10 text-center text-[13.5px] text-muted">
          Nothing to review. Flagged turns from recorded calls show up here.
        </p>
      ) : (
        <ol className="mt-5 space-y-3">
          {queue.items.map((item) => (
            <ReviewCard
              key={key(item)}
              item={item}
              agentName={(item.agent_id && names[item.agent_id]) || item.agent_id || "Unknown agent"}
              answered={answered[key(item)] ?? null}
              onAnswer={(a, text) => answer(item, a, text)}
              onUndo={() => undo(item)}
            />
          ))}
        </ol>
      )}
      {queue && queue.pending > queue.items.length ? (
        <p className="mt-4 text-center text-[12.5px] text-faint">
          Showing the newest {queue.items.length} of {queue.pending}. Refresh after answering these for more.
        </p>
      ) : null}
    </main>
  );
}
