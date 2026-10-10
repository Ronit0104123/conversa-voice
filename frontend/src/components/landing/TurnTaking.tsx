"use client";

import { useState } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { cn } from "@/lib/utils";

// ── Barge-in simulator ────────────────────────────────────────────────────────
// Positions are percentages of the timeline. The caller says "mm-hmm" while the
// agent talks, then really interrupts; each word's start is listed so the agent
// stops right after the Nth word when min-words is N.
const BACKCHANNEL = { start: 20, end: 34, text: "mm-hmm" };
const INTERRUPT = { start: 54, end: 92, text: "Wait, wrong address", words: [54, 64, 72] };
const MIN_WORDS = [1, 2, 3] as const;

function agentStop(bargeIn: boolean, minWords: number): number {
  if (!bargeIn) return 100;
  if (minWords <= 1) return BACKCHANNEL.start + 4; // VAD fires on any speech
  // A word counts once it is transcribed, a beat after it starts.
  return INTERRUPT.words[minWords - 1] + 4;
}

function verdict(bargeIn: boolean, minWords: number): { tone: "good" | "warn"; text: string } {
  if (!bargeIn) return { tone: "warn", text: "Barge-in off: the caller is heard, but the agent always finishes its sentence before answering." };
  if (minWords <= 1) return { tone: "warn", text: "Any speech interrupts, so a polite “mm-hmm” cuts the agent off mid-sentence." };
  return {
    tone: "good",
    text: `The agent talks through “mm-hmm” and stops once it hears ${minWords} words of a real interruption.`,
  };
}

function Toggle({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      onClick={() => onChange(!on)}
      className="inline-flex items-center gap-2.5 text-[13px] font-medium text-ink-2"
    >
      <span className={cn("relative h-5 w-9 rounded-full transition-colors", on ? "bg-brand-600" : "bg-line")}>
        <span className={cn("absolute top-0.5 left-0.5 size-4 rounded-full bg-white shadow-card transition-transform", on && "translate-x-4")} />
      </span>
      {label}
    </button>
  );
}

function Segmented<T extends string | number>({
  value,
  options,
  onChange,
  render,
  disabled,
  label,
}: {
  value: T;
  options: readonly T[];
  onChange: (v: T) => void;
  render: (v: T) => string;
  disabled?: boolean;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className={cn("inline-flex rounded-lg border border-line bg-wash p-0.5", disabled && "opacity-50")}>
      {options.map((o) => (
        <button
          key={String(o)}
          type="button"
          role="radio"
          aria-checked={o === value}
          disabled={disabled}
          onClick={() => onChange(o)}
          className={cn(
            "rounded-md px-2.5 py-1 text-[12.5px] font-medium transition-colors",
            o === value ? "bg-white text-ink shadow-card" : "text-muted hover:text-ink",
          )}
        >
          {render(o)}
        </button>
      ))}
    </div>
  );
}

function BargeInDemo() {
  const [bargeIn, setBargeIn] = useState(true);
  const [minWords, setMinWords] = useState<number>(2);
  const stop = agentStop(bargeIn, minWords);
  const v = verdict(bargeIn, minWords);
  const ignoredBackchannel = !bargeIn || minWords > 1;

  return (
    <div className="card flex h-full flex-col p-6 sm:p-7">
      <p className="text-[12px] font-medium uppercase tracking-wider text-faint">Barge-in · interactive illustration</p>
      <h3 className="mt-2 text-[18px] font-semibold tracking-tight text-ink">Who gets to cut in, and when</h3>

      <div className="mt-5 flex flex-wrap items-center gap-x-6 gap-y-3">
        <Toggle on={bargeIn} onChange={setBargeIn} label="Interruptions" />
        <div className="flex items-center gap-2.5">
          <span className="text-[13px] font-medium text-ink-2">Min words</span>
          <Segmented
            label="Minimum words to interrupt"
            value={minWords}
            options={MIN_WORDS}
            onChange={setMinWords}
            render={(n) => (n === 1 ? "Any" : String(n))}
            disabled={!bargeIn}
          />
        </div>
      </div>

      <div className="mt-6 space-y-3" aria-hidden>
        <div className="grid grid-cols-[52px_1fr] items-center gap-3">
          <span className="text-[12px] font-medium text-muted">Agent</span>
          <div className="relative h-8 rounded-lg bg-line-2">
            <div
              className="absolute inset-y-0 left-0 flex items-center overflow-hidden rounded-lg bg-ink px-2.5 transition-[width] duration-500 ease-out"
              style={{ width: `${stop}%` }}
            >
              <span className="truncate text-[12px] text-white/80">Your order left our warehouse on Monday and should reach you by Thursday…</span>
            </div>
          </div>
        </div>
        <div className="grid grid-cols-[52px_1fr] items-center gap-3">
          <span className="text-[12px] font-medium text-muted">Caller</span>
          <div className="relative h-8 rounded-lg bg-line-2">
            <span
              className={cn(
                "absolute inset-y-1 flex items-center justify-center rounded-md text-[11.5px] font-medium whitespace-nowrap transition-colors",
                ignoredBackchannel ? "border border-dashed border-faint/60 text-faint" : "bg-coral-500 text-white",
              )}
              style={{ left: `${BACKCHANNEL.start}%`, width: `${BACKCHANNEL.end - BACKCHANNEL.start}%` }}
            >
              {BACKCHANNEL.text}
            </span>
            <span
              className={cn(
                "absolute inset-y-1 flex items-center overflow-hidden rounded-md px-2 text-[11.5px] font-medium whitespace-nowrap transition-colors",
                bargeIn && stop > INTERRUPT.start ? "bg-brand-500 text-white" : "bg-brand-100 text-brand-800",
              )}
              style={{ left: `${INTERRUPT.start}%`, width: `${INTERRUPT.end - INTERRUPT.start}%` }}
            >
              <span className="truncate">{INTERRUPT.text}</span>
            </span>
          </div>
        </div>
      </div>

      <p
        className={cn(
          "mt-6 rounded-lg px-3.5 py-2.5 text-[13.5px] leading-relaxed",
          v.tone === "good" ? "bg-brand-50 text-brand-800" : "bg-coral-500/10 text-ink-2",
        )}
        aria-live="polite"
      >
        {v.text}
      </p>

      <dl className="mt-6 grid grid-cols-1 gap-3 border-t border-line-2 pt-5 text-[13.5px] sm:grid-cols-2">
        <div>
          <dt className="font-medium text-ink">Mute during the first message</dt>
          <dd className="mt-0.5 text-muted">Let a greeting or disclosure play in full.</dd>
        </div>
        <div>
          <dt className="font-medium text-ink">Mute during tool calls</dt>
          <dd className="mt-0.5 text-muted">A cough can&apos;t cancel a booking halfway through.</dd>
        </div>
      </dl>
    </div>
  );
}

// ── End-of-turn modes ─────────────────────────────────────────────────────────
// A caller pauses mid-sentence ("to… um… Thursday"). Bars are a stylised
// waveform; each mode marks where it would decide the caller has finished.
const SPEECH_1 = 16;
const PAUSE = 9;
const SPEECH_2 = 13;
const TAIL = 10;
const BARS = Array.from({ length: SPEECH_1 + PAUSE + SPEECH_2 + TAIL }, (_, i) => {
  const inSpeech = i < SPEECH_1 || (i >= SPEECH_1 + PAUSE && i < SPEECH_1 + PAUSE + SPEECH_2);
  return inSpeech ? 0.3 + 0.7 * Math.abs(Math.sin(i * 1.7) * Math.cos(i * 0.6)) : 0.06;
});
const END_OF_SPEECH = SPEECH_1 + PAUSE + SPEECH_2;

type Mode = "auto" | "stt" | "smart_turn" | "silence";
const MODES: Record<Mode, { label: string; at: number; early?: boolean; body: string; params: string[] }> = {
  auto: {
    label: "Auto",
    at: END_OF_SPEECH + 3,
    body: "Uses the speech-to-text's own turn detection when it has one (Deepgram Flux), and Smart Turn otherwise. The right default for most agents.",
    params: ["end_of_turn: auto"],
  },
  stt: {
    label: "STT",
    at: END_OF_SPEECH + 3,
    body: "Deepgram Flux transcribes and predicts the end of turn in one model, so a sentence that trails off mid-thought is less likely to be treated as finished. Lower the threshold for a snappier agent, raise it for fewer cut-offs.",
    params: ["eot_threshold: 0.7", "eot_timeout_ms: 5000"],
  },
  smart_turn: {
    label: "Smart Turn",
    at: END_OF_SPEECH + 4,
    body: "Pipecat's Smart Turn v3, a small open model that runs on CPU, listens to how the sentence sounds to tell a thinking pause from an ending. Works with any speech-to-text.",
    params: ["end_of_turn: smart_turn"],
  },
  silence: {
    label: "Silence",
    at: SPEECH_1 + 6,
    early: true,
    body: "Ends the turn after a fixed stretch of silence. Simple and predictable, but it can answer while the caller is still thinking, as it does here.",
    params: ["silence_timeout_secs: 0.8"],
  },
};
const MODE_ORDER: Mode[] = ["auto", "stt", "smart_turn", "silence"];

function EndOfTurnDemo() {
  const [mode, setMode] = useState<Mode>("auto");
  const m = MODES[mode];
  const markerLeft = `${((m.at + 0.5) / BARS.length) * 100}%`;

  return (
    <div className="card flex h-full flex-col p-6 sm:p-7">
      <p className="text-[12px] font-medium uppercase tracking-wider text-faint">End of turn · interactive illustration</p>
      <h3 className="mt-2 text-[18px] font-semibold tracking-tight text-ink">Telling a pause from an ending</h3>

      <div className="mt-5 max-w-full overflow-x-auto">
        <Segmented label="End-of-turn mode" value={mode} options={MODE_ORDER} onChange={setMode} render={(o) => MODES[o].label} />
      </div>

      <div className="mt-6" aria-hidden>
        <div className="flex justify-between text-[12px] text-muted">
          <span>&ldquo;Move my booking to&hellip;&rdquo;</span>
          <span className="hidden sm:inline">um&hellip;</span>
          <span>&ldquo;Thursday afternoon.&rdquo;</span>
        </div>
        <div className="relative mt-2 flex h-16 items-center gap-[3px]">
          {BARS.map((h, i) => (
            <span
              key={i}
              className={cn(
                "flex-1 rounded-full transition-colors duration-300",
                i < m.at ? "bg-ink/80" : "bg-line",
              )}
              style={{ height: `${Math.round(h * 100)}%` }}
            />
          ))}
          <span
            className={cn(
              "absolute -inset-y-1.5 w-0.5 rounded-full transition-[left] duration-500 ease-out",
              m.early ? "bg-coral-500" : "bg-brand-500",
            )}
            style={{ left: markerLeft }}
          />
        </div>
        <p className={cn("mt-2 text-[12px] font-medium", m.early ? "text-coral-500" : "text-brand-700")}>
          {m.early ? "Agent replies mid-sentence" : "Agent replies after the caller finishes"}
        </p>
      </div>

      <p className="mt-5 text-[14px] leading-relaxed text-muted">{m.body}</p>
      <div className="mt-4 flex flex-wrap gap-2">
        {m.params.map((p) => (
          <code key={p} className="rounded-md border border-line bg-wash px-2 py-0.5 font-mono text-[12px] text-ink-2">
            {p}
          </code>
        ))}
      </div>

      <div className="mt-6 border-t border-line-2 pt-5 text-[13.5px]">
        <p className="font-medium text-ink">Voice activity detection underneath</p>
        <p className="mt-0.5 leading-relaxed text-muted">
          Silero VAD decides what counts as speech at all. Raise its confidence or start time so a fan or a door
          doesn&apos;t register as the caller talking.
        </p>
      </div>
    </div>
  );
}

export function TurnTaking() {
  return (
    <section id="turns" className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">Interruptions &amp; turn-taking</p>
          <h2 className="h-section mt-3">
            Most voice agents feel off <span className="text-muted">because of timing, not words.</span>
          </h2>
          <p className="lead mt-5 max-w-[620px]">
            Agents that talk over people, or wait too long to answer, feel broken. Conversa exposes the settings that
            control this, per agent, in plain language. Try them below.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 lg:grid-cols-2">
          <Reveal className="h-full">
            <BargeInDemo />
          </Reveal>
          <Reveal delay={0.05} className="h-full">
            <EndOfTurnDemo />
          </Reveal>
        </div>
      </div>
    </section>
  );
}
