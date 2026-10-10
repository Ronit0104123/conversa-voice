"use client";

import { AudioLines, Brain, LoaderCircle, Mic, Play, Send, Square, Volume2 } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { startRecording, toWav16k, type Recording } from "@/lib/audio";
import { useCatalog } from "@/lib/publicData";
import { API_URL, cn } from "@/lib/utils";

type Tab = "stt" | "llm" | "tts";

const TABS: { id: Tab; label: string; icon: typeof Mic; blurb: string }[] = [
  { id: "stt", label: "Speech-to-text", icon: Mic, blurb: "Record yourself and compare two recognizers on the same audio." },
  { id: "llm", label: "Language model", icon: Brain, blurb: "Chat by text with the demo agent's prompt and model, streamed token by token." },
  { id: "tts", label: "Text-to-speech", icon: AudioLines, blurb: "Type a line, pick a voice and hear how fast it comes back." },
];

async function errorText(r: Response): Promise<string> {
  if (r.status === 429) return "You've hit the playground limit. Give it a few minutes.";
  try {
    const body = await r.json();
    if (typeof body.detail === "string") return body.detail;
  } catch {}
  return `Request failed (${r.status}).`;
}

function Ms({ ms, label }: { ms: number | null; label: string }) {
  if (ms == null) return null;
  return (
    <span className="chip !py-0.5 font-mono text-[11.5px]">
      {label} {ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`}
    </span>
  );
}

// ── Speech-to-text ────────────────────────────────────────────────────────────

const STT_ENGINES = [
  { id: "deepgram", label: "Deepgram Nova-3" },
  { id: "sarvam", label: "Sarvam Saaras v3" },
] as const;
type SttResult = { transcript: string; latency_ms: number; model: string } | { error: string };
const MAX_SECONDS = 15;

function SpeechToText() {
  const [language, setLanguage] = useState("en-IN");
  const [phase, setPhase] = useState<"idle" | "recording" | "working" | "done" | "error">("idle");
  const [seconds, setSeconds] = useState(0);
  const [level, setLevel] = useState(0);
  const [results, setResults] = useState<Record<string, SttResult>>({});
  const [error, setError] = useState("");
  const [hasAudio, setHasAudio] = useState(false);
  const rec = useRef<Recording | null>(null);
  const timer = useRef<number | null>(null);
  const wav = useRef<Blob | null>(null);

  useEffect(() => () => {
    rec.current?.cancel();
    if (timer.current) cancelAnimationFrame(timer.current);
  }, []);

  const transcribe = async (audio: Blob) => {
    setPhase("working");
    setResults({});
    const run = async (provider: string): Promise<[string, SttResult]> => {
      const form = new FormData();
      form.append("audio", audio, "audio.wav");
      form.append("provider", provider);
      form.append("language", language);
      try {
        const r = await fetch(`${API_URL}/api/playground/stt`, { method: "POST", body: form });
        if (!r.ok) return [provider, { error: await errorText(r) }];
        return [provider, await r.json()];
      } catch {
        return [provider, { error: "Couldn't reach the server." }];
      }
    };
    // Both engines on the same audio, in parallel, results shown as they land.
    await Promise.all(STT_ENGINES.map((e) => run(e.id).then(([id, res]) => setResults((r) => ({ ...r, [id]: res })))));
    setPhase("done");
  };

  const stop = async () => {
    if (!rec.current) return;
    if (timer.current) cancelAnimationFrame(timer.current);
    const blob = await rec.current.stop();
    rec.current = null;
    setLevel(0);
    try {
      const { wav: audio, seconds: secs } = await toWav16k(blob);
      if (secs < 0.4) {
        setError("That was too short. Hold on a little longer.");
        setPhase("error");
        return;
      }
      wav.current = audio;
      setHasAudio(true);
      await transcribe(audio);
    } catch {
      setError("Couldn't read the recording in this browser.");
      setPhase("error");
    }
  };

  const start = async () => {
    setError("");
    try {
      rec.current = await startRecording();
    } catch {
      setError("Microphone access was blocked. Allow it in the address bar and try again.");
      setPhase("error");
      return;
    }
    setPhase("recording");
    const began = performance.now();
    const tick = () => {
      const s = (performance.now() - began) / 1000;
      setSeconds(s);
      setLevel(rec.current?.level() ?? 0);
      if (s >= MAX_SECONDS) {
        stop();
        return;
      }
      timer.current = requestAnimationFrame(tick);
    };
    timer.current = requestAnimationFrame(tick);
  };

  const recording = phase === "recording";
  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[0.9fr_1.1fr]">
      <div>
        <p className="text-[14px] leading-relaxed text-muted">
          Say a sentence with a name, a number and a date, for example{" "}
          <span className="text-ink">&ldquo;I&apos;m Ronit Jain, book me for the fifth of November at 4:30.&rdquo;</span>
        </p>
        <label className="mt-5 block text-[12.5px] font-medium text-faint">
          Language
          <select
            value={language}
            onChange={(e) => setLanguage(e.target.value)}
            disabled={recording || phase === "working"}
            className="mt-1.5 block h-10 w-full rounded-xl border border-line bg-white px-3 text-[14px] text-ink"
          >
            <option value="en-IN">English (India)</option>
            <option value="en-US">English (US)</option>
            <option value="hi-IN">Hindi</option>
            <option value="multi">Auto-detect / mixed</option>
          </select>
        </label>

        <div className="mt-5 flex items-center gap-4">
          <button
            type="button"
            onClick={recording ? stop : start}
            disabled={phase === "working"}
            className={cn(
              "relative grid size-16 shrink-0 place-items-center rounded-full text-white transition-colors",
              recording ? "bg-coral-500" : "bg-ink hover:bg-ink-2",
            )}
            aria-label={recording ? "Stop recording" : "Start recording"}
          >
            {recording ? (
              <span
                className="absolute inset-0 rounded-full border-4 border-coral-500/30"
                style={{ transform: `scale(${1 + level * 0.45})` }}
                aria-hidden
              />
            ) : null}
            {phase === "working" ? <LoaderCircle className="animate-spin" size={22} /> : recording ? <Square size={20} /> : <Mic size={22} />}
          </button>
          <div className="min-w-0 text-[14px]">
            <p className="font-medium text-ink">
              {recording ? "Listening… tap to stop" : phase === "working" ? "Transcribing with both engines…" : "Tap to record"}
            </p>
            <p className="font-mono text-[12.5px] text-faint">
              {recording ? `${seconds.toFixed(1)} s / ${MAX_SECONDS} s` : "Audio is sent once, never stored"}
            </p>
          </div>
        </div>
        {recording ? (
          <div className="mt-4 flex h-8 items-end gap-[3px]" aria-hidden>
            {Array.from({ length: 28 }, (_, i) => (
              <span
                key={i}
                className="w-1.5 rounded-full bg-coral-500/70 transition-[height] duration-75"
                style={{ height: `${Math.max(8, level * 100 * (0.45 + 0.55 * Math.abs(Math.sin(i * 1.7 + seconds * 6))))}%` }}
              />
            ))}
          </div>
        ) : null}
        {error ? <p className="mt-4 text-[13.5px] text-coral-500">{error}</p> : null}
        {hasAudio && phase === "done" ? (
          <button type="button" onClick={() => wav.current && transcribe(wav.current)} className="mt-4 text-[13px] font-medium text-brand-700 hover:underline">
            Run again on the same audio
          </button>
        ) : null}
      </div>

      <div className="space-y-3">
        {STT_ENGINES.map((e) => {
          const r = results[e.id];
          return (
            <div key={e.id} className="rounded-xl border border-line bg-white p-4">
              <div className="flex items-center justify-between gap-3">
                <p className="text-[13.5px] font-semibold text-ink">{e.label}</p>
                {r && "latency_ms" in r ? <Ms ms={r.latency_ms} label="round trip" /> : null}
              </div>
              <p className={cn("mt-2 min-h-[44px] text-[15px] leading-relaxed", r && "transcript" in r ? "text-ink" : "text-faint")}>
                {!r
                  ? phase === "working"
                    ? "…"
                    : "The transcript appears here."
                  : "error" in r
                    ? <span className="text-coral-500">{r.error}</span>
                    : r.transcript || <span className="text-faint">(no speech recognized)</span>}
              </p>
            </div>
          );
        })}
        <p className="text-[12.5px] leading-relaxed text-faint">
          Live calls stream audio to Deepgram Flux, which also decides when you&apos;ve finished speaking. Flux is
          streaming-only, so this playground uses each provider&apos;s one-shot API instead.
        </p>
      </div>
    </div>
  );
}

// ── Language model ────────────────────────────────────────────────────────────

type Msg = { role: "user" | "assistant"; content: string };
const STARTERS = ["What can you do?", "How do you handle interruptions?", "Book me a haircut tomorrow morning"];

function LanguageModel() {
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [stats, setStats] = useState<{ ttft: number | null; total: number | null; model: string }>({ ttft: null, total: null, model: "" });
  const [error, setError] = useState("");
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [messages]);

  const send = async (text: string) => {
    const content = text.trim().slice(0, 600);
    if (!content || busy) return;
    const history = [...messages, { role: "user" as const, content }].slice(-12);
    setMessages([...history, { role: "assistant", content: "" }]);
    setInput("");
    setBusy(true);
    setError("");
    const t0 = performance.now();
    let ttft: number | null = null;
    try {
      const r = await fetch(`${API_URL}/api/playground/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: history.filter((m) => m.content) }),
      });
      if (!r.ok || !r.body) {
        setError(await errorText(r));
        setMessages(history);
        return;
      }
      const model = r.headers.get("X-Model") ?? "";
      const reader = r.body.getReader();
      const decoder = new TextDecoder();
      let reply = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        const chunk = decoder.decode(value, { stream: true });
        if (chunk && ttft == null) {
          ttft = performance.now() - t0;
          setStats({ ttft, total: null, model });
        }
        reply += chunk;
        setMessages([...history, { role: "assistant", content: reply }]);
      }
      setStats({ ttft, total: performance.now() - t0, model });
    } catch {
      setError("Couldn't reach the server.");
      setMessages(history);
    } finally {
      setBusy(false);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    send(input);
  };

  return (
    <div className="flex flex-col">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Ms ms={stats.ttft} label="first token" />
        <Ms ms={stats.total} label="full reply" />
        {stats.model ? <span className="chip !py-0.5 font-mono text-[11.5px]">{stats.model}</span> : null}
        {messages.length ? (
          <button type="button" onClick={() => setMessages([])} className="ml-auto text-[12.5px] font-medium text-muted hover:text-ink">
            Clear
          </button>
        ) : null}
      </div>
      <div ref={scroller} className="scrollbar-thin h-[300px] space-y-2.5 overflow-y-auto rounded-xl border border-line bg-wash p-4">
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
            <p className="text-[14px] text-muted">The same prompt as the voice demo, as text. Try one:</p>
            <div className="flex flex-wrap justify-center gap-2">
              {STARTERS.map((s) => (
                <button key={s} type="button" onClick={() => send(s)} className="chip hover:border-ink/30 hover:text-ink">
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m, i) => (
            <div key={i} className={cn("flex", m.role === "user" ? "justify-end" : "justify-start")}>
              <div
                className={cn(
                  "max-w-[85%] whitespace-pre-wrap rounded-2xl px-3.5 py-2 text-[14px] leading-[1.5]",
                  m.role === "user" ? "rounded-br-md bg-ink text-white" : "rounded-bl-md border border-line bg-white text-ink",
                )}
              >
                {m.content || <span className="inline-block h-3 w-3 animate-pulse rounded-full bg-faint/50 align-middle" />}
              </div>
            </div>
          ))
        )}
      </div>
      {error ? <p className="mt-2 text-[13.5px] text-coral-500">{error}</p> : null}
      <form onSubmit={submit} className="mt-3 flex gap-2">
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          maxLength={600}
          placeholder="Message the agent…"
          aria-label="Message"
          className="h-11 min-w-0 flex-1 rounded-xl border border-line bg-white px-3.5 text-[14.5px] outline-none focus:border-ink"
        />
        <button type="submit" disabled={busy || !input.trim()} className="btn-primary h-11 !px-4 disabled:opacity-40" aria-label="Send">
          {busy ? <LoaderCircle size={16} className="animate-spin" /> : <Send size={16} />}
        </button>
      </form>
    </div>
  );
}

// ── Text-to-speech ────────────────────────────────────────────────────────────

type Clip = { id: number; url: string; label: string; ms: number };

function TextToSpeech() {
  const { data: catalog } = useCatalog();
  const [provider, setProvider] = useState<"sarvam" | "deepgram">("sarvam");
  const [voice, setVoice] = useState("priya");
  const [speed, setSpeed] = useState(1);
  const [text, setText] = useState("Hi, I'm Ava. I can answer questions, book appointments and hand you to a person whenever you like.");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [clips, setClips] = useState<Clip[]>([]);
  const audio = useRef<HTMLAudioElement | null>(null);

  const voices = (catalog?.tts.find((p) => p.id === provider)?.voices ?? []).filter(
    (v) => provider !== "deepgram" || v.id.startsWith("aura"),
  );

  useEffect(() => () => clips.forEach((c) => URL.revokeObjectURL(c.url)), [clips]);

  const pickProvider = (p: "sarvam" | "deepgram") => {
    setProvider(p);
    setVoice(p === "sarvam" ? "priya" : "aura-2-thalia-en");
  };

  const play = (url: string) => {
    audio.current?.pause();
    audio.current = new Audio(url);
    audio.current.play().catch(() => {});
  };

  const speak = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      const r = await fetch(`${API_URL}/api/playground/tts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text.trim().slice(0, 280), provider, voice, speed }),
      });
      if (!r.ok) {
        setError(await errorText(r));
        return;
      }
      const ms = Number(r.headers.get("X-Latency-Ms") ?? 0);
      const url = URL.createObjectURL(await r.blob());
      const label = voices.find((v) => v.id === voice)?.label ?? voice;
      setClips((c) => [{ id: Date.now(), url, label: `${provider === "sarvam" ? "Sarvam" : "Deepgram"} · ${label}`, ms }, ...c].slice(0, 4));
      play(url);
    } catch {
      setError("Couldn't reach the server.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1.1fr_0.9fr]">
      <div>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={280}
          rows={4}
          aria-label="Text to speak"
          className="w-full resize-none rounded-xl border border-line bg-white p-3.5 text-[15px] leading-relaxed text-ink outline-none focus:border-ink"
        />
        <p className="mt-1 text-right font-mono text-[11.5px] text-faint">{text.length}/280</p>
        <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <p className="text-[12.5px] font-medium text-faint">Provider</p>
            <div className="mt-1.5 inline-flex rounded-lg border border-line bg-wash p-0.5" role="radiogroup" aria-label="Provider">
              {(["sarvam", "deepgram"] as const).map((p) => (
                <button
                  key={p}
                  type="button"
                  role="radio"
                  aria-checked={provider === p}
                  onClick={() => pickProvider(p)}
                  className={cn(
                    "rounded-md px-3 py-1.5 text-[13px] font-medium transition-colors",
                    provider === p ? "bg-white text-ink shadow-card" : "text-muted hover:text-ink",
                  )}
                >
                  {p === "sarvam" ? "Sarvam Bulbul v3" : "Deepgram Aura-2"}
                </button>
              ))}
            </div>
          </div>
          <label className="block text-[12.5px] font-medium text-faint">
            Voice
            <select
              value={voice}
              onChange={(e) => setVoice(e.target.value)}
              className="mt-1.5 block h-10 w-full rounded-xl border border-line bg-white px-3 text-[14px] text-ink"
            >
              {(voices.length ? voices : [{ id: voice, label: voice }]).map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        {provider === "sarvam" ? (
          <label className="mt-4 block text-[12.5px] font-medium text-faint">
            Pace <span className="font-mono text-ink">{speed.toFixed(2)}×</span>
            <input type="range" min={0.6} max={1.6} step={0.05} value={speed} onChange={(e) => setSpeed(Number(e.target.value))} className="mt-2 w-full accent-brand-600" />
          </label>
        ) : null}
        <button type="button" onClick={speak} disabled={busy || !text.trim()} className="btn-primary mt-5 h-11 disabled:opacity-40">
          {busy ? <LoaderCircle size={16} className="animate-spin" /> : <Volume2 size={16} />} Speak
        </button>
        {error ? <p className="mt-3 text-[13.5px] text-coral-500">{error}</p> : null}
      </div>

      <div>
        <p className="text-[12.5px] font-medium text-faint">Generated clips</p>
        <div className="mt-2 space-y-2">
          {clips.length === 0 ? (
            <p className="rounded-xl border border-dashed border-line p-5 text-center text-[14px] text-faint">
              Try two voices with the same line and compare them here.
            </p>
          ) : (
            clips.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => play(c.url)}
                className="flex w-full items-center gap-3 rounded-xl border border-line bg-white px-3.5 py-2.5 text-left hover:border-ink/30"
              >
                <span className="grid size-8 shrink-0 place-items-center rounded-full bg-ink text-white">
                  <Play size={13} />
                </span>
                <span className="min-w-0 flex-1 truncate text-[14px] font-medium text-ink">{c.label}</span>
                <Ms ms={c.ms} label="audio in" />
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}

// ── Section ───────────────────────────────────────────────────────────────────

export function Playground() {
  const [tab, setTab] = useState<Tab>("stt");
  const active = TABS.find((t) => t.id === tab)!;
  return (
    <section id="playground" className="border-t border-line-2 bg-wash py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">Playground</p>
          <h2 className="h-section mt-3">Try each stage on its own.</h2>
          <p className="lead mt-5">
            A voice agent is three models in a row. Poke at each one here, against the same providers the agents use,
            with real round-trip times.
          </p>
        </Reveal>

        <Reveal className="card mt-12 overflow-hidden">
          <div className="flex flex-col gap-3 border-b border-line-2 px-5 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-7">
            <div className="flex gap-1 overflow-x-auto" role="tablist" aria-label="Pipeline stage">
              {TABS.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={tab === t.id}
                  onClick={() => setTab(t.id)}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-2 rounded-full px-3.5 py-2 text-[14px] font-medium transition-colors",
                    tab === t.id ? "bg-ink text-white" : "text-muted hover:bg-line-2 hover:text-ink",
                  )}
                >
                  <t.icon size={15} /> {t.label}
                </button>
              ))}
            </div>
            <p className="text-[13px] text-muted sm:max-w-[320px] sm:text-right">{active.blurb}</p>
          </div>
          <div className="p-5 sm:p-7">
            {/* Kept mounted so each tab keeps its state while you switch. */}
            <div hidden={tab !== "stt"}>
              <SpeechToText />
            </div>
            <div hidden={tab !== "llm"}>
              <LanguageModel />
            </div>
            <div hidden={tab !== "tts"}>
              <TextToSpeech />
            </div>
          </div>
        </Reveal>
      </div>
    </section>
  );
}
