"use client";

import { motion } from "framer-motion";
import { AudioLines, Brain, Ear, Hand, Mic, Play, RotateCcw, Speaker, Webhook, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { useCatalog, useLatency } from "@/lib/publicData";
import { cn } from "@/lib/utils";

type StageId = "caller" | "stt" | "llm" | "tools" | "tts" | "playback";

type Stage = {
  id: StageId;
  icon: LucideIcon;
  title: string;
  short: string;
  what: string;
  config: string[];
  /** Key in /api/public/latency median_ms (measured on this server's calls). */
  metric?: string;
  catalog?: "stt" | "llm" | "tts";
  sample: string;
};

const STAGES: Stage[] = [
  {
    id: "caller",
    icon: Mic,
    title: "Caller audio",
    short: "WebRTC / phone",
    what: "The caller's microphone streams 20 ms audio frames to the server over WebRTC (browser) or a phone media stream. Silero VAD marks where speech starts and stops.",
    config: ["turn_taking.vad_confidence", "turn_taking.vad_start_secs", "turn_taking.vad_stop_secs"],
    sample: "🎙  “Can I book a table for four tomorrow at eight?”",
  },
  {
    id: "stt",
    icon: Ear,
    title: "Speech-to-text + end of turn",
    short: "Transcribe, decide they're done",
    what: "Audio is transcribed as it streams. The hard part is deciding the caller has finished: Deepgram Flux predicts end of turn itself; other recognizers pair with Smart Turn (a small model that listens to intonation) or a silence timer.",
    config: ["stt.provider / model / language", "stt.keyterms", "turn_taking.end_of_turn", "turn_taking.eot_threshold", "turn_taking.silence_timeout_secs"],
    metric: "stt_ttfb",
    catalog: "stt",
    sample: "“Can I book a table for four tomorrow at eight?”  · end of turn ✓",
  },
  {
    id: "llm",
    icon: Brain,
    title: "Language model",
    short: "Think, maybe call a tool",
    what: "The transcript joins the conversation and the LLM streams a reply. The system prompt is rendered per call with {{variables}}, today's date and the agent's knowledge. Replies are capped in code (one question, ~40 words) so the agent never monologues.",
    config: ["system_prompt + {{variables}}", "llm.provider / model / temperature", "llm.reasoning_effort", "call.max_reply_words"],
    metric: "llm_ttfb",
    catalog: "llm",
    sample: "→ reserve_table(date=2026-10-11, time=20:00, party_size=4)",
  },
  {
    id: "tools",
    icon: Webhook,
    title: "Webhook tools",
    short: "Your APIs",
    what: "When the model calls a tool, the runtime POSTs the arguments to your URL and hands your JSON response back to the model. The caller is muted while it runs, so a cough doesn't cancel the booking.",
    config: ["tools[].url / method / headers", "tools[].parameters (JSON Schema)", "tools[].speak_on_start", "turn_taking.mute_during_tool_calls"],
    sample: "← { \"reserved\": true, \"confirmation\": \"TBL-4821\" }",
  },
  {
    id: "tts",
    icon: AudioLines,
    title: "Text-to-speech",
    short: "Voice, sentence by sentence",
    what: "Text is spoken as soon as the first sentence is ready, so audio starts before the model has finished writing. Leaked JSON or markdown is stripped before it can be spoken.",
    config: ["tts.provider / voice / model", "tts.language", "tts.speed"],
    metric: "tts_ttfb",
    catalog: "tts",
    sample: "🔊  “You're booked for four tomorrow at 8 PM. Your code is TBL-4821.”",
  },
  {
    id: "playback",
    icon: Speaker,
    title: "Playback + barge-in",
    short: "Audio back to the caller",
    what: "Audio streams back to the caller. If they talk over the agent, an interruption cancels the LLM and TTS mid-sentence and the agent listens again. Barge-in can require a minimum number of words so “mm-hmm” doesn't cut it off.",
    config: ["turn_taking.interruptions_enabled", "turn_taking.interruption_min_words", "turn_taking.mute_during_first_message"],
    sample: "Caller hears the reply",
  },
];

const TIMELINE: StageId[] = ["stt", "llm", "tts"];
const COLOR: Record<string, string> = { stt: "bg-sky-500", llm: "bg-brand-500", tools: "bg-amber-500", tts: "bg-coral-500" };

function fmt(ms: number) {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}

export function PipelineExplorer() {
  const { data: latency } = useLatency();
  const { data: catalog } = useCatalog();
  const [selected, setSelected] = useState<StageId>("stt");
  const [running, setRunning] = useState<StageId | null>(null);
  const [done, setDone] = useState<StageId[]>([]);
  const [interrupted, setInterrupted] = useState(false);
  const timers = useRef<number[]>([]);

  // Only measured numbers are shown; stages without a measurement show none.
  const ms = (s: Stage): number | null => (s.metric ? latency?.median_ms[s.metric] ?? null : null);
  const timed = TIMELINE.map((id) => STAGES.find((s) => s.id === id)!).filter((s) => ms(s) != null);
  const total = timed.reduce((sum, s) => sum + (ms(s) ?? 0), 0);

  const clear = () => {
    timers.current.forEach((t) => clearTimeout(t));
    timers.current = [];
  };
  useEffect(() => clear, []);

  const play = () => {
    clear();
    setDone([]);
    setInterrupted(false);
    // Each stage lights up in proportion to its measured duration (a turn plays in ~4 s).
    const scale = total ? Math.min(1, 4000 / total) : 1;
    let at = 0;
    for (const s of STAGES) {
      // Playback lingers so there's time to try "Interrupt".
      const dur = s.id === "playback" ? 2200 : Math.max(450, (ms(s) ?? 0) * scale);
      timers.current.push(window.setTimeout(() => {
        setRunning(s.id);
        setSelected(s.id);
      }, at));
      at += dur;
      timers.current.push(window.setTimeout(() => setDone((d) => [...d, s.id]), at));
    }
    timers.current.push(window.setTimeout(() => setRunning(null), at + 200));
  };

  const interrupt = () => {
    clear();
    setInterrupted(true);
    setRunning(null);
    setSelected("playback");
  };

  const current = STAGES.find((s) => s.id === selected)!;
  const providers = current.catalog ? catalog?.[current.catalog] ?? [] : [];

  return (
    <section id="pipeline" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[760px]">
          <p className="eyebrow">Under the hood</p>
          <h2 className="h-section mt-3">One turn, end to end.</h2>
          <p className="lead mt-5">
            Click a stage to see what it does and which settings control it, or play a turn and watch where the time
            goes. Every latency shown is a median measured on this server&apos;s recent calls.
          </p>
        </Reveal>

        <Reveal className="mt-12">
          {/* Stage strip */}
          <div className="scrollbar-thin -mx-4 overflow-x-auto px-4 pb-2">
            <ol className="flex min-w-[860px] items-stretch gap-2">
              {STAGES.map((s, i) => {
                const active = running === s.id;
                const isDone = done.includes(s.id);
                return (
                  <li key={s.id} className="flex flex-1 items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setSelected(s.id)}
                      aria-pressed={selected === s.id}
                      className={cn(
                        "relative flex h-full w-full flex-col items-start rounded-xl border bg-white p-3.5 text-left transition-all",
                        selected === s.id ? "border-ink shadow-card" : "border-line hover:border-ink/30",
                        s.id === "tools" && "border-dashed",
                      )}
                    >
                      {active ? (
                        <motion.span
                          layoutId="pulse"
                          className="absolute inset-0 rounded-xl ring-2 ring-brand-500"
                          transition={{ type: "spring", stiffness: 400, damping: 32 }}
                        />
                      ) : null}
                      <span
                        className={cn(
                          "grid size-8 place-items-center rounded-lg transition-colors",
                          active ? "bg-brand-600 text-white" : isDone ? "bg-brand-100 text-brand-800" : "bg-line-2 text-ink-2",
                        )}
                      >
                        <s.icon size={16} />
                      </span>
                      <span className="mt-2.5 text-[13.5px] font-semibold leading-tight text-ink">{s.title}</span>
                      <span className="mt-0.5 text-[12px] text-muted">{s.short}</span>
                      {s.metric ? (
                        <span className="mt-2 font-mono text-[11.5px] text-faint">
                          {ms(s) != null ? `${fmt(ms(s)!)} median` : "not measured yet"}
                        </span>
                      ) : null}
                    </button>
                    {i < STAGES.length - 1 ? <span className="h-px w-3 shrink-0 bg-line" aria-hidden /> : null}
                  </li>
                );
              })}
            </ol>
          </div>

          {/* Controls + latency budget */}
          <div className="mt-5 flex flex-col gap-4 rounded-xl border border-line bg-white p-4 sm:p-5 lg:flex-row lg:items-center">
            <div className="flex shrink-0 gap-2">
              <button type="button" onClick={play} className="btn-primary h-10 !px-4 !text-[14px]">
                {done.length ? <RotateCcw size={15} /> : <Play size={15} />} {done.length ? "Replay" : "Play a turn"}
              </button>
              <button
                type="button"
                onClick={interrupt}
                disabled={running !== "tts" && running !== "playback"}
                className="btn-ghost h-10 !px-4 !text-[14px] disabled:opacity-40"
                title="Talk over the agent while it's speaking"
              >
                <Hand size={15} /> Interrupt
              </button>
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex items-baseline justify-between gap-3 text-[12.5px]">
                <span className="text-muted">Time from end of speech to first audio</span>
                <span className="font-mono font-semibold text-ink">
                  {latency?.median_ms.user_to_bot ? fmt(latency.median_ms.user_to_bot) : "not measured yet"}
                </span>
              </div>
              <div className="mt-2 flex h-3 overflow-hidden rounded-full bg-line-2">
                {timed.map((s) => (
                  <motion.button
                    type="button"
                    key={s.id}
                    onClick={() => setSelected(s.id)}
                    className={cn("h-full", COLOR[s.id], !done.includes(s.id) && running !== s.id && done.length > 0 && "opacity-30")}
                    style={{ width: `${((ms(s) ?? 0) / total) * 100}%` }}
                    aria-label={`${s.title}: ${fmt(ms(s) ?? 0)}`}
                    title={`${s.title}: ${fmt(ms(s) ?? 0)} median`}
                  />
                ))}
              </div>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
                {timed.map((s) => (
                  <span key={s.id} className="inline-flex items-center gap-1.5 text-[12px] text-muted">
                    <span className={cn("size-2 rounded-full", COLOR[s.id])} /> {s.title.split(" +")[0]} {fmt(ms(s) ?? 0)}
                  </span>
                ))}
                {!timed.length ? <span className="text-[12px] text-faint">Make a call above to measure each stage.</span> : null}
              </div>
            </div>
          </div>

          {/* Stage detail */}
          <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-[1.2fr_0.8fr]">
            <div className="rounded-xl border border-line bg-white p-6">
              <div className="flex items-center gap-2.5">
                <current.icon size={18} className="text-brand-700" />
                <h3 className="text-[17px] font-semibold tracking-tight text-ink">{current.title}</h3>
              </div>
              <p className="mt-3 text-[15px] leading-relaxed text-muted">{current.what}</p>
              <p className="mt-4 text-[12px] font-medium text-faint">Example</p>
              <div className="mt-1.5 rounded-lg bg-wash px-3.5 py-2.5 font-mono text-[12.5px] text-ink-2">
                {interrupted && current.id === "playback"
                  ? "✋  Caller: “Actually, make it nine.”  → InterruptionFrame: TTS + LLM cancelled, listening again"
                  : current.sample}
              </div>
              <p className="mt-5 text-[12.5px] font-medium text-faint">Configured per agent in the Studio</p>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {current.config.map((c) => (
                  <span key={c} className="rounded-md border border-line-2 bg-wash px-2 py-1 font-mono text-[11.5px] text-ink-2">
                    {c}
                  </span>
                ))}
              </div>
            </div>
            <div className="rounded-xl border border-line bg-white p-6">
              <p className="text-[12.5px] font-medium text-faint">{current.catalog ? "Providers you can pick" : "Stage notes"}</p>
              {current.catalog ? (
                <ul className="mt-3 space-y-2">
                  {(providers.length ? providers : []).map((p) => (
                    <li key={p.id} className="flex items-start justify-between gap-3 text-[14px]">
                      <span className="min-w-0">
                        <span className="font-medium text-ink">{p.label}</span>
                        {p.latency ? <span className="block text-[12.5px] text-muted">{p.latency}</span> : null}
                      </span>
                      <span className={cn("mt-1 size-2 shrink-0 rounded-full", p.key_present ? "bg-brand-500" : "bg-line")} title={p.key_present ? "Configured on this server" : "No key on this server"} />
                    </li>
                  ))}
                  {!providers.length ? <li className="text-[14px] text-faint">Loading…</li> : null}
                </ul>
              ) : (
                <p className="mt-3 text-[14px] leading-relaxed text-muted">
                  {current.id === "tools"
                    ? "Tools are optional and run only when the model asks for one, so their time depends on your API. Try the live webhook call in the section below."
                    : current.id === "caller"
                      ? "Browser calls use WebRTC with echo cancellation. Phone calls arrive as 8 kHz media streams through the same pipeline."
                      : "Interruptions are what make a voice agent feel like a conversation instead of a recording. Try the barge-in simulator below."}
                </p>
              )}
              {latency ? (
                <p className="mt-5 border-t border-line-2 pt-4 text-[12px] text-faint">
                  Based on {latency.calls} recent call{latency.calls === 1 ? "" : "s"} on this server.
                </p>
              ) : null}
            </div>
          </div>
        </Reveal>
      </div>
    </section>
  );
}
