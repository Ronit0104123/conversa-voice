"use client";

import { RTVIEvent, type BotTTSTextData, type TranscriptData } from "@pipecat-ai/client-js";
import {
  usePipecatClient,
  usePipecatClientMicControl,
  usePipecatClientTransportState,
  useRTVIClientEvent,
} from "@pipecat-ai/client-react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowUp,
  CircleAlert,
  Keyboard,
  LoaderCircle,
  Mic,
  MicOff,
  Phone,
  PhoneOff,
  RotateCcw,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { API_URL, cn, formatDuration } from "@/lib/utils";
import { ActionCard, type AgentAction } from "./ActionCard";
import { normalizeStack, SERVICE_LABEL, stackServices, type Stack } from "./stack";
import { VoiceOrb, type OrbMode } from "./VoiceOrb";

export type CallSuggestion = { label: string; say: string };

export type LiveCallProps = {
  /** Agent to call; the backend defaults to the public "demo" agent. */
  agentId?: string;
  /** Admin token, required by the backend for non-public agents. */
  adminToken?: string;
  /** Per-call overrides for the agent's {{variables}}. */
  variables?: Record<string, string>;
  compact?: boolean;
  suggestions?: CallSuggestion[];
  /** Called once when a call that connected has ended, with its call id. */
  onCallEnded?: (callId: string) => void;
  /** Shown before the call starts; replaced by the name the runtime reports. */
  agentName?: string;
  subtitle?: string;
  /** Runs before connecting (e.g. save the agent); return false to cancel. */
  beforeStart?: () => Promise<boolean>;
  startLabel?: string;
  footnote?: string;
  className?: string;
};

type Phase = "idle" | "connecting" | "live" | "ended" | "error";
type AssistantItem = {
  kind: "assistant";
  text: string;
  latencyMs?: number;
  stages?: Record<string, number>;
  interrupted?: boolean;
};
type NewItem = { kind: "user"; text: string } | AssistantItem | { kind: "action"; action: AgentAction };
type Item = NewItem & { id: number };

const DEFAULT_SUGGESTIONS: CallSuggestion[] = [
  { label: "Ask", say: "“What can you help me with?”" },
  { label: "Interrupt", say: "start talking while the agent is mid-sentence" },
  { label: "Finish", say: "say goodbye and let the agent hang up" },
];

function Bubble({ item }: { item: Item & { kind: "user" | "assistant" } }) {
  const isUser = item.kind === "user";
  const a = item.kind === "assistant" ? item : null;
  const stageTitle = a?.stages
    ? Object.entries(a.stages)
        .map(([k, v]) => `${k.replace(/_/g, " ")} ${Math.round(v)} ms`)
        .join(" · ")
    : "";
  return (
    <div className={cn("flex animate-fade-up flex-col", isUser ? "items-end" : "items-start")}>
      <div
        className={cn(
          "max-w-[86%] rounded-2xl px-3.5 py-2 text-[14px] leading-[1.45]",
          isUser ? "rounded-br-md bg-ink text-white" : "rounded-bl-md bg-line-2 text-ink",
        )}
      >
        {item.text}
      </div>
      {a && (a.latencyMs !== undefined || a.interrupted) ? (
        <div className="mt-1 flex items-center gap-1.5 pl-1 text-[11px] text-faint">
          {a.latencyMs !== undefined ? (
            <span className="font-mono" title={stageTitle ? `Response time. ${stageTitle}` : "Response time: end of your speech to first audio"}>
              {Math.round(a.latencyMs)} ms
            </span>
          ) : null}
          {a.interrupted ? <span>· cut off</span> : null}
        </div>
      ) : null}
    </div>
  );
}

function StackStrip({ stack }: { stack: Stack }) {
  return (
    <div className="scrollbar-thin flex gap-1.5 overflow-x-auto border-b border-line-2 px-5 py-2">
      {stackServices(stack).map(({ service, part }) => (
        <span
          key={service}
          className={cn(
            "inline-flex shrink-0 items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[11px]",
            part.mock ? "border-amber-500/30 bg-amber-500/10 text-ink-2" : "border-line bg-wash text-ink-2",
          )}
          title={part.mock ? "Simulated: this provider's API key is missing" : undefined}
        >
          <span className="text-faint">{SERVICE_LABEL[service]}</span>
          {part.provider}
          {part.detail ? <span className="text-muted">· {part.detail}</span> : null}
        </span>
      ))}
    </div>
  );
}

export function LiveCall({
  agentId,
  adminToken,
  variables,
  compact = false,
  suggestions = DEFAULT_SUGGESTIONS,
  onCallEnded,
  agentName,
  subtitle,
  beforeStart,
  startLabel,
  footnote,
  className,
}: LiveCallProps) {
  const client = usePipecatClient();
  const transportState = usePipecatClientTransportState();
  const { enableMic, isMicEnabled } = usePipecatClientMicControl();

  // Local lifecycle; "live" is derived from the transport below.
  const [localPhase, setPhase] = useState<Exclude<Phase, "live">>("idle");
  const [error, setError] = useState<string | null>(null);
  const [botSpeaking, setBotSpeaking] = useState(false);
  const [userSpeaking, setUserSpeaking] = useState(false);
  const [awaitingReply, setAwaitingReply] = useState(false);
  const [items, setItems] = useState<Item[]>([]);
  const [latency, setLatency] = useState<number | null>(null);
  const [stack, setStack] = useState<Stack | null>(null);
  const [remoteName, setRemoteName] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [typing, setTyping] = useState(false);
  const [draft, setDraft] = useState("");
  const nextId = useRef(0);
  const scroller = useRef<HTMLDivElement>(null);
  const userSpeakingRef = useRef(false);
  const callId = useRef<string | null>(null);
  const endReported = useRef(false);
  // Per-turn latency bookkeeping: stage metrics arrive before the turn's total.
  const turnStages = useRef<Record<string, number>>({});
  const pendingLatency = useRef<{ ms: number; stages: Record<string, number> } | null>(null);
  // Set when the agent starts a new reply, so each reply gets its own bubble.
  const newReply = useRef(false);

  const displayName = remoteName ?? agentName ?? "Agent";

  const push = useCallback((item: NewItem) => {
    setItems((list) => [...list, { ...item, id: nextId.current++ }]);
  }, []);

  /** Append agent speech to the open assistant bubble, or open a new one. */
  const appendAssistant = useCallback((text: string) => {
    const chunk = text.trim();
    if (!chunk) return;
    const startNew = newReply.current;
    newReply.current = false;
    setItems((list) => {
      const last = list[list.length - 1];
      if (last && last.kind === "assistant" && !startNew) {
        const glue = /^[,.!?;:’'”)]/.test(chunk) ? "" : " ";
        return [...list.slice(0, -1), { ...last, text: `${last.text}${glue}${chunk}` }];
      }
      const pending = pendingLatency.current;
      pendingLatency.current = null;
      return [
        ...list,
        { id: nextId.current++, kind: "assistant", text: chunk, latencyMs: pending?.ms, stages: pending?.stages },
      ];
    });
  }, []);

  /** Attach a turn's response time to its reply bubble (or hold it until the bubble opens). */
  const attachLatency = useCallback((ms: number) => {
    const stages = { ...turnStages.current };
    setItems((list) => {
      const lastUser = list.findLastIndex((i) => i.kind === "user");
      const idx = list.findLastIndex((i) => i.kind === "assistant");
      const target = idx > lastUser ? list[idx] : null;
      if (target && target.kind === "assistant" && target.latencyMs === undefined) {
        const next = [...list];
        next[idx] = { ...target, latencyMs: ms, stages };
        return next;
      }
      pendingLatency.current = { ms, stages };
      return list;
    });
  }, []);

  const startTurn = useCallback(() => {
    turnStages.current = {};
    pendingLatency.current = null;
  }, []);

  // Before the call: the demo agent's public name and stack.
  useEffect(() => {
    if (agentName || (agentId && agentId !== "demo")) return;
    let alive = true;
    fetch(`${API_URL}/api/public/demo`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!alive || !d) return;
        if (d.agent_name) setRemoteName(String(d.agent_name));
        setStack((s) => s ?? normalizeStack(d.stack));
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [agentId, agentName]);

  const phase: Phase =
    transportState === "ready" || transportState === "connected"
      ? "live"
      : transportState === "error"
        ? "error"
        : localPhase;
  const wasLive = useRef(false);
  useEffect(() => {
    if (phase === "live") wasLive.current = true;
  }, [phase]);

  useEffect(() => {
    if (phase !== "live") return;
    const id = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(id);
  }, [phase]);

  const reportEnded = useCallback(() => {
    if (endReported.current || !wasLive.current) return;
    endReported.current = true;
    if (callId.current) onCallEnded?.(callId.current);
  }, [onCallEnded]);

  useRTVIClientEvent(
    RTVIEvent.BotStartedSpeaking,
    useCallback(() => {
      setBotSpeaking(true);
      setAwaitingReply(false);
    }, []),
  );
  useRTVIClientEvent(
    RTVIEvent.BotStoppedSpeaking,
    useCallback(() => {
      setBotSpeaking(false);
      // The agent stopped while the caller was talking: a barge-in.
      if (!userSpeakingRef.current) return;
      setItems((list) => {
        const idx = list.length - 1;
        const last = list[idx];
        if (!last || last.kind !== "assistant") return list;
        return [...list.slice(0, idx), { ...last, interrupted: true }];
      });
    }, []),
  );
  useRTVIClientEvent(
    RTVIEvent.UserStartedSpeaking,
    useCallback(() => {
      userSpeakingRef.current = true;
      setUserSpeaking(true);
      startTurn();
    }, [startTurn]),
  );
  useRTVIClientEvent(
    RTVIEvent.UserStoppedSpeaking,
    useCallback(() => {
      userSpeakingRef.current = false;
      setUserSpeaking(false);
      setAwaitingReply(true);
    }, []),
  );
  useRTVIClientEvent(
    RTVIEvent.Disconnected,
    useCallback(() => {
      if (!wasLive.current) return;
      setPhase("ended");
      reportEnded();
    }, [reportEnded]),
  );
  useRTVIClientEvent(
    RTVIEvent.ServerMessage,
    useCallback(
      (data: { type?: string; [k: string]: unknown }) => {
        if (data?.type === "action") {
          push({
            kind: "action",
            action: { kind: String(data.kind ?? "tool"), title: String(data.title ?? "Tool"), detail: data.detail as string | undefined },
          });
        } else if (data?.type === "metric" && typeof data.name === "string") {
          const value = Number(data.value_ms);
          if (!Number.isFinite(value)) return;
          if (data.name === "user_to_bot") {
            setLatency(value);
            attachLatency(value);
          } else {
            turnStages.current[data.name] = value;
          }
        } else if (data?.type === "session") {
          if (typeof data.session_id === "string") callId.current = data.session_id;
          const agent = data.agent as { name?: unknown } | undefined;
          if (agent && typeof agent.name === "string" && agent.name) setRemoteName(agent.name);
          const s = normalizeStack(data.stack);
          if (s) setStack(s);
          setRecording(data.recording === true);
        }
      },
      [push, attachLatency],
    ),
  );
  useRTVIClientEvent(
    RTVIEvent.UserTranscript,
    useCallback(
      (data: TranscriptData) => {
        if (data.final && data.text.trim()) push({ kind: "user", text: data.text.trim() });
      },
      [push],
    ),
  );
  useRTVIClientEvent(
    RTVIEvent.BotLlmStarted,
    useCallback(() => {
      newReply.current = true;
    }, []),
  );
  // Captions follow what the TTS actually speaks (sentences or words, any provider).
  useRTVIClientEvent(
    RTVIEvent.BotTtsText,
    useCallback((data: BotTTSTextData) => appendAssistant(data.text), [appendAssistant]),
  );

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [items]);

  const start = async () => {
    if (!client) return;
    setError(null);
    const fail = (message: string) => {
      setError(message);
      setPhase("error");
    };
    if (beforeStart) {
      setPhase("connecting");
      let ok = false;
      try {
        ok = await beforeStart();
      } catch {
        ok = false;
      }
      if (!ok) return setPhase("idle");
    }
    setItems([]);
    setLatency(null);
    setSeconds(0);
    setTyping(false);
    startTurn();
    wasLive.current = false;
    endReported.current = false;
    callId.current = null;
    userSpeakingRef.current = false;
    setPhase("connecting");
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      return fail(
        "Your browser only allows the microphone on secure pages. Open http://localhost:3000 on this computer, or use an https:// address.",
      );
    }
    try {
      const health = await fetch(`${API_URL}/api/health`, { cache: "no-store" });
      if (!health.ok) throw new Error(String(health.status));
    } catch {
      return fail(`The voice server isn't reachable at ${API_URL}. Start it with “make dev” and try again.`);
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((t) => t.stop());
    } catch (e) {
      const name = e instanceof DOMException ? e.name : "";
      return fail(
        name === "NotFoundError"
          ? "No microphone was found. Connect one, or start the call and type instead."
          : "Microphone access is blocked. Click the lock icon next to the address bar, allow the microphone, and try again.",
      );
    }
    const body: { agent_id: string; variables: Record<string, string>; admin_token?: string } = {
      agent_id: agentId ?? "demo",
      variables: { ...variables },
    };
    if (adminToken) body.admin_token = adminToken;
    try {
      await client.startBotAndConnect({
        endpoint: `${API_URL}/start`,
        requestData: { transport: "webrtc", enableDefaultIceServers: true, body },
        timeout: 20000,
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      console.error("[Conversa] call failed to start:", e);
      fail(`The call couldn't connect (${msg}). Check that the voice server is running and this agent is available, then try again.`);
      void client.disconnect().catch(() => {});
    }
  };

  const hangUp = async () => {
    await client?.disconnect();
    setPhase("ended");
    setBotSpeaking(false);
    setUserSpeaking(false);
    userSpeakingRef.current = false;
    reportEnded();
  };

  const sendTyped = async (e: FormEvent) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || !client) return;
    setDraft("");
    startTurn();
    push({ kind: "user", text });
    setAwaitingReply(true);
    await client.sendText(text, { run_immediately: true, audio_response: true });
  };

  const actions = items.flatMap((i) => (i.kind === "action" ? [i.action] : []));
  const replies = items.flatMap((i) => (i.kind === "assistant" && i.latencyMs !== undefined ? [i.latencyMs] : []));
  // Median, not mean: one slow turn (a tool call, a network blip) shouldn't define the call.
  const sorted = [...replies].sort((a, b) => a - b);
  const medianLatency = sorted.length
    ? sorted.length % 2
      ? sorted[(sorted.length - 1) / 2]
      : (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2
    : null;

  const orbMode: OrbMode =
    phase === "connecting"
      ? "connecting"
      : phase !== "live"
        ? "idle"
        : botSpeaking
          ? "speaking"
          : userSpeaking
            ? "listening"
            : awaitingReply
              ? "thinking"
              : "listening";

  const status =
    phase === "connecting"
      ? "Connecting…"
      : botSpeaking
        ? `${displayName} is speaking`
        : userSpeaking
          ? "Listening…"
          : awaitingReply
            ? "Thinking…"
            : !isMicEnabled
              ? "You're muted"
              : "Go ahead, I'm listening";

  const mocked = stack ? stackServices(stack).filter((s) => s.part.mock) : [];
  const notice = mocked.length
    ? `${mocked.map((s) => SERVICE_LABEL[s.service]).join(" and ")} ${mocked.length > 1 ? "are" : "is"} simulated: no API key is set for ${mocked.length > 1 ? "those providers" : "that provider"}.`
    : null;

  return (
    <div
      className={cn(
        "relative flex w-full flex-col overflow-hidden rounded-2xl border border-line bg-white shadow-float",
        compact ? "h-[540px]" : "h-[600px]",
        className,
      )}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-3 border-b border-line-2 px-5 py-3.5">
        <div className="flex min-w-0 items-center gap-3">
          <div className="relative shrink-0">
            <div className="grid h-9 w-9 place-items-center rounded-full bg-brand-600 text-[13px] font-semibold text-white">
              {displayName.slice(0, 1).toUpperCase()}
            </div>
            <span
              className={cn(
                "absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2 border-white",
                phase === "live" ? "bg-brand-500" : "bg-faint",
              )}
            />
          </div>
          <div className="min-w-0 leading-tight">
            <p className="truncate text-[14px] font-semibold text-ink">{displayName}</p>
            <p className="truncate text-[12px] text-muted">{subtitle ?? "Voice agent"}</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {latency !== null && phase === "live" ? (
            <span className="chip py-0.5! text-[12px]! font-mono" title="Last response time: end of your speech to the agent's first audio">
              {Math.round(latency)} ms
            </span>
          ) : null}
          {phase === "live" ? (
            <span
              className="chip py-0.5! text-[12px]! font-mono"
              title={recording ? "This call is being recorded" : undefined}
            >
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-coral-500" />
              {recording ? "REC " : ""}
              {formatDuration(seconds)}
            </span>
          ) : null}
        </div>
      </div>

      {stack && phase !== "idle" && phase !== "error" ? <StackStrip stack={stack} /> : null}
      {notice ? <div className="border-b border-line-2 bg-wash px-5 py-2 text-[12px] text-muted">{notice}</div> : null}

      <AnimatePresence mode="wait" initial={false}>
        {phase === "live" ? (
          <motion.div
            key="live"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="flex min-h-0 flex-1 flex-col"
          >
            <div className="flex items-center gap-3 px-5 pt-4 pb-2">
              <VoiceOrb mode={orbMode} size={48} />
              <div className="min-w-0">
                <p className="truncate text-[15px] font-semibold text-ink" aria-live="polite">
                  {status}
                </p>
                <p className="text-[12px] text-muted">Speak naturally. You can interrupt anytime.</p>
              </div>
            </div>
            <div ref={scroller} className="scrollbar-thin flex-1 space-y-2.5 overflow-y-auto px-5 py-3">
              {items.length === 0 ? (
                <p className="pt-8 text-center text-[13px] text-faint">The conversation will appear here…</p>
              ) : (
                items.map((item) =>
                  item.kind === "action" ? (
                    <ActionCard key={item.id} action={item.action} className="mx-auto w-[86%]" />
                  ) : (
                    <Bubble key={item.id} item={item} />
                  ),
                )
              )}
            </div>
            <div className="border-t border-line-2 p-3">
              {typing ? (
                <form onSubmit={sendTyped} className="flex items-center gap-2">
                  <input
                    autoFocus
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    placeholder={`Type a message to ${displayName}…`}
                    aria-label="Message"
                    className="h-11 min-w-0 flex-1 rounded-full border border-line bg-wash px-4 text-[14px] outline-none placeholder:text-faint focus:border-brand-400 focus:bg-white"
                  />
                  <button type="submit" aria-label="Send" className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-ink text-white hover:bg-ink-2">
                    <ArrowUp size={18} />
                  </button>
                  <button
                    type="button"
                    onClick={() => setTyping(false)}
                    aria-label="Back to voice"
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full border border-line text-ink-2 hover:bg-wash"
                  >
                    <Mic size={18} />
                  </button>
                </form>
              ) : (
                <div className="flex items-center justify-center gap-3">
                  <button
                    onClick={() => enableMic(!isMicEnabled)}
                    aria-label={isMicEnabled ? "Mute microphone" : "Unmute microphone"}
                    className={cn(
                      "grid h-12 w-12 place-items-center rounded-full border transition-colors",
                      isMicEnabled ? "border-line bg-white text-ink hover:bg-wash" : "border-coral-500/30 bg-coral-500/10 text-coral-500",
                    )}
                  >
                    {isMicEnabled ? <Mic size={20} /> : <MicOff size={20} />}
                  </button>
                  <button onClick={hangUp} className="btn h-12 bg-coral-500 px-6 text-[15px] text-white hover:brightness-95">
                    <PhoneOff size={18} /> End call
                  </button>
                  <button
                    onClick={() => setTyping(true)}
                    aria-label="Type instead"
                    className="grid h-12 w-12 place-items-center rounded-full border border-line bg-white text-ink hover:bg-wash"
                  >
                    <Keyboard size={20} />
                  </button>
                </div>
              )}
            </div>
          </motion.div>
        ) : phase === "ended" ? (
          <motion.div key="ended" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex min-h-0 flex-1 flex-col px-6 py-6">
            <p className="text-[13px] font-medium text-muted">Call ended · {formatDuration(seconds)}</p>
            <h3 className="mt-1 text-[22px] font-semibold tracking-tight text-ink">
              {actions.length ? `${actions.length} action${actions.length > 1 ? "s" : ""} taken` : `Thanks for talking to ${displayName}.`}
            </h3>
            <dl className="mt-4 grid grid-cols-2 gap-2 text-[13px]">
              <div className="rounded-xl border border-line-2 bg-wash px-3 py-2">
                <dt className="text-faint">Replies</dt>
                <dd className="font-mono text-ink">{items.filter((i) => i.kind === "assistant").length}</dd>
              </div>
              <div className="rounded-xl border border-line-2 bg-wash px-3 py-2">
                <dt className="text-faint">Median response</dt>
                <dd className="font-mono text-ink">{medianLatency !== null ? `${Math.round(medianLatency)} ms` : "–"}</dd>
              </div>
            </dl>
            <div className="scrollbar-thin mt-4 flex-1 space-y-2 overflow-y-auto">
              {actions.length ? (
                actions.map((a, i) => <ActionCard key={i} action={a} />)
              ) : (
                <p className="text-[14px] text-muted">No tools were called on this call.</p>
              )}
            </div>
            <button onClick={start} className="btn-primary mt-4 w-full">
              <RotateCcw size={16} /> {startLabel ?? "Start a new call"}
            </button>
          </motion.div>
        ) : (
          <motion.div
            key="idle"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            className="scrollbar-thin flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-6 pt-5 pb-5 text-center"
          >
            <VoiceOrb mode={phase === "connecting" ? "connecting" : "idle"} size={compact ? 88 : 112} />
            <h3 className="mt-2 text-[22px] font-semibold tracking-tight text-ink">
              {phase === "connecting" ? "Connecting…" : `Talk to ${displayName}`}
            </h3>
            <p className="mt-1.5 max-w-75 text-[14px] leading-relaxed text-muted">
              Speak naturally, or type if you&apos;re somewhere noisy.
            </p>

            {phase === "error" && error ? (
              <div
                role="alert"
                className="mt-4 flex w-full items-start gap-2 rounded-xl border border-coral-500/25 bg-coral-500/[0.06] px-3 py-2.5 text-left text-[13px] text-ink-2"
              >
                <CircleAlert size={16} className="mt-0.5 shrink-0 text-coral-500" />
                {error}
              </div>
            ) : suggestions.length ? (
              <div className="mt-5 w-full text-left">
                <p className="mb-2 text-[11.5px] font-medium uppercase tracking-wider text-faint">Try it</p>
                <ul className="divide-y divide-line-2 rounded-xl border border-line-2 bg-wash">
                  {suggestions.map((s) => (
                    <li key={s.label} className="truncate px-3 py-2 text-[13px] text-ink-2">
                      <span className="font-semibold text-ink">{s.label}</span> {s.say}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <div className="mt-auto w-full pt-4">
              <button onClick={start} disabled={!client || phase === "connecting"} className="btn-brand h-12 w-full text-[16px]">
                {phase === "connecting" ? <LoaderCircle size={18} className="animate-spin" /> : <Phone size={18} />}
                {phase === "connecting" ? "Connecting" : phase === "error" ? "Try again" : (startLabel ?? "Start a call")}
              </button>
              {footnote ? <p className="mt-2 text-[11.5px] text-faint">{footnote}</p> : null}
              <p className="mt-2 text-[11.5px] text-faint">Calls may be recorded to improve the agent.</p>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
