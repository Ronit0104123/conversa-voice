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
  Lock,
  Mic,
  MicOff,
  Phone,
  PhoneOff,
  RotateCcw,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { API_URL, cn, formatDuration } from "@/lib/utils";
import { ActionCard, type AgentAction } from "./ActionCard";
import { VoiceOrb, type OrbMode } from "./VoiceOrb";

type StackPart = { provider: string; mode: string; model?: string };
type Stack = { live: boolean; stt: StackPart; llm: StackPart; tts: StackPart };
type Phase = "idle" | "connecting" | "live" | "ended" | "error";
type NewItem = { kind: "user" | "assistant"; text: string } | { kind: "action"; action: AgentAction };
type Item = NewItem & { id: number };

const SUGGESTIONS = [
  { label: "Book a physical", say: "as Jordan Lee, born 3/3/1988" },
  { label: "Reschedule", say: "as Marcus Johnson, born 7/14/1962" },
  { label: "Ask", say: "“Do you take Blue Shield?”" },
];

function Bubble({ role, text }: { role: "user" | "assistant"; text: string }) {
  const isUser = role === "user";
  return (
    <div className={cn("flex animate-fade-up", isUser ? "justify-end" : "justify-start")}>
      <div
        className={cn(
          "max-w-[86%] rounded-2xl px-3.5 py-2 text-[14px] leading-[1.45]",
          isUser ? "rounded-br-md bg-ink text-white" : "rounded-bl-md bg-line-2 text-ink",
        )}
      >
        {text}
      </div>
    </div>
  );
}

export function LiveCall({ compact = false }: { compact?: boolean }) {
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
  const nextId = useRef(0);
  const [latency, setLatency] = useState<number | null>(null);
  const [stack, setStack] = useState<Stack | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [typing, setTyping] = useState(false);
  const [draft, setDraft] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const callStartedAt = useRef<number>(0);

  const push = useCallback((item: NewItem) => {
    setItems((list) => [...list, { ...item, id: nextId.current++ }]);
  }, []);

  // Set when Ava starts a new reply, so each reply gets its own bubble.
  const newReply = useRef(false);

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
      return [...list, { id: nextId.current++, kind: "assistant", text: chunk }];
    });
  }, []);

  const actions = items.flatMap((i) => (i.kind === "action" ? [i.action] : []));

  // Learn whether the backend runs live models (shown before the call starts).
  useEffect(() => {
    fetch(`${API_URL}/api/config`)
      .then((r) => (r.ok ? r.json() : null))
      .then((cfg) => cfg && setStack(cfg.stack))
      .catch(() => {});
  }, []);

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

  useRTVIClientEvent(RTVIEvent.BotStartedSpeaking, useCallback(() => { setBotSpeaking(true); setAwaitingReply(false); }, []));
  useRTVIClientEvent(RTVIEvent.BotStoppedSpeaking, useCallback(() => setBotSpeaking(false), []));
  useRTVIClientEvent(RTVIEvent.UserStartedSpeaking, useCallback(() => setUserSpeaking(true), []));
  useRTVIClientEvent(
    RTVIEvent.UserStoppedSpeaking,
    useCallback(() => {
      setUserSpeaking(false);
      setAwaitingReply(true);
    }, []),
  );
  useRTVIClientEvent(
    RTVIEvent.Disconnected,
    useCallback(() => {
      if (wasLive.current) setPhase("ended");
    }, []),
  );
  useRTVIClientEvent(
    RTVIEvent.ServerMessage,
    useCallback((data: { type?: string; [k: string]: unknown }) => {
      if (data?.type === "action") {
        push({ kind: "action", action: { kind: String(data.kind), title: String(data.title), detail: data.detail as string } });
      } else if (data?.type === "metric" && data.name === "user_to_bot") {
        setLatency(Number(data.value_ms));
      } else if (data?.type === "session") {
        setStack(data.stack as Stack);
      }
    }, [push]),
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
    setItems([]);
    setLatency(null);
    setSeconds(0);
    wasLive.current = false;
    setPhase("connecting");
    callStartedAt.current = Date.now();
    const fail = (message: string) => {
      setError(message);
      setPhase("error");
    };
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
    try {
      await client.startBotAndConnect({
        endpoint: `${API_URL}/start`,
        requestData: { transport: "webrtc", enableDefaultIceServers: true, body: { source: "website" } },
        timeout: 20000,
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      console.error("[Conversa] call failed to start:", e);
      fail(`The call couldn't connect (${msg}). Check that the voice server is running, then try again.`);
      void client.disconnect().catch(() => {});
    }
  };

  const hangUp = async () => {
    await client?.disconnect();
    setPhase("ended");
    setBotSpeaking(false);
    setUserSpeaking(false);
  };

  const sendTyped = async (e: FormEvent) => {
    e.preventDefault();
    const text = draft.trim();
    if (!text || !client) return;
    setDraft("");
    push({ kind: "user", text });
    setAwaitingReply(true);
    await client.sendText(text, { run_immediately: true, audio_response: true });
  };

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
      ? "Connecting securely…"
      : botSpeaking
        ? "Ava is speaking"
        : userSpeaking
          ? "Listening…"
          : awaitingReply
            ? "Thinking…"
            : !isMicEnabled
              ? "You're muted"
              : "Go ahead — I'm listening";

  const notice = !stack || stack.live
    ? null
    : stack.llm.mode === "live"
      ? stack.stt.mode === "live"
        ? "Voice output is simulated until a Deepgram key is added."
        : "Speech is simulated until a Deepgram key is added. Type (keyboard icon) to talk to the real assistant."
      : "Demo mode: scripted replies.";

  return (
    <div
      className={cn(
        "relative flex w-full flex-col overflow-hidden rounded-2xl border border-line bg-white shadow-float",
        compact ? "h-[540px]" : "h-[600px]",
      )}
    >
      {/* Header */}
      <div className="flex items-center justify-between border-b border-line-2 px-5 py-3.5">
        <div className="flex items-center gap-3">
          <div className="relative">
            <div className="grid h-9 w-9 place-items-center rounded-full bg-brand-600 text-[13px] font-semibold text-white">
              A
            </div>
            <span
              className={cn(
                "absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2 border-white",
                phase === "live" ? "bg-brand-500" : "bg-faint",
              )}
            />
          </div>
          <div className="leading-tight">
            <p className="text-[14px] font-semibold text-ink">Ava</p>
            <p className="text-[12px] text-muted">Front desk · Harbor Family Medicine</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {latency !== null && phase === "live" ? (
            <span className="chip !py-0.5 !text-[12px] font-mono" title="Time from the end of your speech to Ava's first audio">
              {Math.round(latency)} ms
            </span>
          ) : null}
          {phase === "live" ? (
            <span className="chip !py-0.5 !text-[12px] font-mono">
              <span className="h-1.5 w-1.5 rounded-full bg-coral-500 animate-pulse" />
              {formatDuration(seconds)}
            </span>
          ) : (
            <span className="chip !py-0.5 !text-[12px]">
              <Lock size={11} /> Encrypted
            </span>
          )}
        </div>
      </div>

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
              <div>
                <p className="text-[15px] font-semibold text-ink">{status}</p>
                <p className="text-[12px] text-muted">Speak naturally — you can interrupt anytime.</p>
              </div>
            </div>
            <div ref={scroller} className="scrollbar-thin flex-1 space-y-2.5 overflow-y-auto px-5 py-3">
              {items.length === 0 ? (
                <p className="pt-8 text-center text-[13px] text-faint">Ava will greet you in a moment…</p>
              ) : (
                items.map((item) =>
                  item.kind === "action" ? (
                    <ActionCard key={item.id} action={item.action} className="mx-auto w-[86%]" />
                  ) : (
                    <Bubble key={item.id} role={item.kind} text={item.text} />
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
                    placeholder="Type a message to Ava…"
                    className="h-11 flex-1 rounded-full border border-line bg-wash px-4 text-[14px] outline-none placeholder:text-faint focus:border-brand-400 focus:bg-white"
                  />
                  <button type="submit" aria-label="Send" className="grid h-11 w-11 place-items-center rounded-full bg-ink text-white hover:bg-ink-2">
                    <ArrowUp size={18} />
                  </button>
                  <button type="button" onClick={() => setTyping(false)} aria-label="Back to voice" className="grid h-11 w-11 place-items-center rounded-full border border-line text-ink-2 hover:bg-wash">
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
                  <button
                    onClick={hangUp}
                    className="btn h-12 bg-coral-500 px-6 text-[15px] text-white hover:brightness-95"
                  >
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
          <motion.div key="ended" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex flex-1 flex-col px-6 py-6">
            <p className="text-[13px] font-medium text-muted">Call summary · {formatDuration(seconds)}</p>
            <h3 className="mt-1 text-[22px] font-semibold tracking-tight text-ink">
              {actions.some((a) => a.kind === "booked") ? "Appointment booked." : "Thanks for trying Ava."}
            </h3>
            <div className="scrollbar-thin mt-4 flex-1 space-y-2 overflow-y-auto">
              {actions.length ? (
                actions.map((a, i) => <ActionCard key={i} action={a} />)
              ) : (
                <p className="text-[14px] text-muted">No actions were taken on this call. Try booking a visit as Jordan Lee (born March 3, 1988).</p>
              )}
            </div>
            <button onClick={start} className="btn-primary mt-4 w-full">
              <RotateCcw size={16} /> Start a new call
            </button>
          </motion.div>
        ) : (
          <motion.div key="idle" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex min-h-0 flex-1 flex-col items-center px-6 pt-5 pb-5 text-center">
            <VoiceOrb mode={phase === "connecting" ? "connecting" : "idle"} size={compact ? 96 : 112} />
            <h3 className="mt-2 text-[24px] font-semibold tracking-tight text-ink">
              {phase === "connecting" ? "Connecting…" : "Talk to Ava"}
            </h3>
            <p className="mt-1.5 max-w-[300px] text-[14px] leading-relaxed text-muted">
              Ava answers for a demo clinic. Speak naturally, or type if you&apos;re somewhere noisy.
            </p>

            {phase === "error" && error ? (
              <div className="mt-4 flex w-full items-start gap-2 rounded-xl border border-coral-500/25 bg-coral-500/[0.06] px-3 py-2.5 text-left text-[13px] text-ink-2">
                <CircleAlert size={16} className="mt-0.5 shrink-0 text-coral-500" />
                {error}
              </div>
            ) : (
              <div className="mt-5 w-full text-left">
                <p className="mb-2 text-[11.5px] font-medium uppercase tracking-wider text-faint">Try it</p>
                <ul className="divide-y divide-line-2 rounded-xl border border-line-2 bg-wash">
                  {SUGGESTIONS.map((s) => (
                    <li key={s.label} className="truncate px-3 py-2 text-[13px] text-ink-2">
                      <span className="font-semibold text-ink">{s.label}</span> {s.say}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="mt-auto w-full pt-4">
              <button onClick={start} disabled={!client || phase === "connecting"} className="btn-brand h-12 w-full text-[16px]">
                {phase === "connecting" ? <LoaderCircle size={18} className="animate-spin" /> : <Phone size={18} />}
                {phase === "connecting" ? "Connecting" : phase === "error" ? "Try again" : "Start a call"}
              </button>
              <p className="mt-2 text-[11.5px] text-faint">Demo clinic. Please don&apos;t share real health information.</p>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
