"use client";

import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { CallerTurn, CallFlag, FlagType, TurnLog } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useAudioUrl } from "../audio";
import { Badge } from "../ui";

const ENDED_BY: Record<CallerTurn["ended_by"], string> = {
  model: "Smart Turn",
  wait_cap: "wait cap",
  silence: "silence timer",
  hangup: "hang-up",
};

export const FLAG_LABEL: Record<FlagType, string> = {
  cut_off: "cut off",
  late_end: "ended late",
  talked_over: "talked over",
  slow_reply: "slow reply",
  slow_tool: "slow tool",
  missed_speech: "missed speech",
  caller_correction: "caller corrected",
  agent_asked_again: "asked again",
};

const lastSpeechEnd = (t: CallerTurn) => (t.speech.length ? t.speech[t.speech.length - 1][1] : null);
const ms = (secs: number | null | undefined) => (secs === null || secs === undefined ? null : Math.round(secs * 1000));

/** Plays one span of the call recording (both tracks), loaded on first click. */
function ClipButton({ callId, start, end }: { callId: string; start: number; end: number }) {
  const [active, setActive] = useState(false);
  const [playing, setPlaying] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);
  const path = active ? `/api/calls/${encodeURIComponent(callId)}/clip?start=${start.toFixed(2)}&end=${end.toFixed(2)}&channel=both` : null;
  const { url, error } = useAudioUrl(path);

  useEffect(() => {
    if (!url) return;
    const el = new Audio(url);
    audio.current = el;
    el.onended = () => setPlaying(false);
    void el.play().then(() => setPlaying(true)).catch(() => setPlaying(false));
    return () => {
      el.pause();
      audio.current = null;
    };
  }, [url]);

  const toggle = () => {
    if (!active) return setActive(true);
    const el = audio.current;
    if (!el) return;
    if (el.paused) void el.play().then(() => setPlaying(true));
    else {
      el.pause();
      setPlaying(false);
    }
  };

  return (
    <button
      type="button"
      onClick={toggle}
      title={error ?? "Play this turn (caller and agent)"}
      className={cn("grid h-7 w-7 shrink-0 place-items-center rounded-md border border-line text-ink-2 hover:bg-wash", error && "text-coral-500")}
    >
      {playing ? <Pause size={12} /> : <Play size={12} />}
    </button>
  );
}

/** One caller turn on a strip: speech runs, Smart Turn verdicts, the end and the reply. */
function Strip({ turn }: { turn: CallerTurn }) {
  const from = turn.speech[0]?.[0] ?? turn.end ?? 0;
  const to = Math.max(turn.reply?.[0] ?? 0, turn.end ?? 0, lastSpeechEnd(turn) ?? 0, from + 0.5) + 0.3;
  const x = (t: number) => `${(((t - from) / (to - from)) * 100).toFixed(2)}%`;
  const w = (a: number, b: number) => `${Math.max(((b - a) / (to - from)) * 100, 0.6).toFixed(2)}%`;
  return (
    <div className="relative h-5 rounded bg-line-2/60" aria-hidden>
      {turn.speech.map(([a, b], i) => (
        <span key={i} className="absolute top-1 h-3 rounded-sm bg-brand-500" style={{ left: x(a), width: w(a, b) }} />
      ))}
      {turn.reply ? (
        <span className="absolute top-1 h-3 rounded-sm bg-ink-2/35" style={{ left: x(turn.reply[0]), width: w(turn.reply[0], Math.min(turn.reply[1] ?? to, to)) }} />
      ) : null}
      {turn.predictions.map((p, i) => (
        <span
          key={i}
          className={cn("absolute top-0 h-5 w-[2px]", p.complete ? "bg-emerald-600" : "bg-amber-500")}
          style={{ left: x(p.at) }}
        />
      ))}
      {turn.end !== null ? <span className="absolute -top-0.5 h-6 w-[2px] bg-ink" style={{ left: x(turn.end) }} /> : null}
    </div>
  );
}

export function TurnTimeline({ log, flags, callId, canPlay }: { log: TurnLog; flags: CallFlag[]; callId: string; canPlay: boolean }) {
  if (!log.turns.length) return <p className="text-[13px] text-muted">No caller turns were timed on this call.</p>;
  const flagsFor = (index: number) => flags.filter((f) => f.turn === index);
  return (
    <div className="space-y-3">
      {flags.length ? (
        <p className="text-[12.5px] text-ink-2">
          {flags.length} flagged {flags.length === 1 ? "moment" : "moments"} on {new Set(flags.map((f) => f.turn)).size} of {log.turns.length} turns
        </p>
      ) : null}
      <p className="flex flex-wrap gap-x-3 gap-y-1 text-[11.5px] text-faint">
        <span><span className="mr-1 inline-block h-2 w-3 rounded-sm bg-brand-500 align-middle" />caller</span>
        <span><span className="mr-1 inline-block h-2 w-3 rounded-sm bg-ink-2/35 align-middle" />agent reply</span>
        <span><span className="mr-1 inline-block h-3 w-[2px] bg-amber-500 align-middle" />Smart Turn: not done</span>
        <span><span className="mr-1 inline-block h-3 w-[2px] bg-emerald-600 align-middle" />done</span>
        <span><span className="mr-1 inline-block h-3 w-[2px] bg-ink align-middle" />turn ended</span>
      </p>
      <ol className="space-y-2.5">
        {log.turns.map((turn) => {
          const spoke = lastSpeechEnd(turn);
          const wait = ms(turn.end !== null && spoke !== null ? turn.end - spoke : null);
          const reply = ms(turn.reply && spoke !== null ? turn.reply[0] - spoke : null);
          const verdict = turn.predictions[turn.predictions.length - 1];
          const start = Math.max(0, (turn.speech[0]?.[0] ?? 0) - 0.3);
          const end = (turn.reply?.[0] ?? turn.end ?? spoke ?? start) + 1.0;
          return (
            <li key={turn.index} className={cn("rounded-lg border p-2.5", flagsFor(turn.index).length ? "border-amber-500/40" : "border-line-2")}>
              <div className="flex items-start gap-2">
                {canPlay && turn.speech.length ? <ClipButton callId={callId} start={start} end={Math.min(end, start + 60)} /> : null}
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] text-ink">
                    <span className="mr-1.5 font-mono text-[11.5px] text-faint">#{turn.index + 1}</span>
                    {turn.text || <span className="text-faint">(no transcript)</span>}
                  </p>
                  <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11.5px] text-muted">
                    <Badge>{ENDED_BY[turn.ended_by]}{verdict ? ` · p ${verdict.p.toFixed(2)}` : ""}</Badge>
                    {wait !== null ? <span title="From the end of the caller's speech to the end of the turn">waited {wait} ms</span> : null}
                    {reply !== null ? <span title="From the end of the caller's speech to the agent's first audio">· reply {reply} ms</span> : null}
                    {turn.barge_in ? <Badge tone="warn">barge-in</Badge> : null}
                    {turn.tools?.map((t, i) => (
                      <Badge key={i} tone="info">{t.name}{t.end !== null ? ` ${Math.round((t.end - t.start) * 1000)} ms` : ""}</Badge>
                    ))}
                  </div>
                  {flagsFor(turn.index).length ? (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {flagsFor(turn.index).map((f, i) => (
                        <Badge key={i} tone={f.stage === "latency" ? "neutral" : "danger"} title={f.detail}>
                          {FLAG_LABEL[f.type] ?? f.type}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                </div>
              </div>
              <div className="mt-2">
                <Strip turn={turn} />
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
