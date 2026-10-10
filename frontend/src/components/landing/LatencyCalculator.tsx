"use client";

import { motion } from "framer-motion";
import { FlaskConical, Gauge, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { useLatency } from "@/lib/publicData";
import { API_URL, cn } from "@/lib/utils";

type BenchRow = { provider: string; model?: string; voice?: string; ok: boolean; ms?: number | null; error?: string; transcript?: string };
type Bench = {
  measured_at: string;
  sentence: string;
  llm: BenchRow[];
  tts: BenchRow[];
  stt: BenchRow[];
  method: Record<"llm" | "tts" | "stt", string>;
};

const LABEL: Record<string, string> = {
  ollama: "Ollama Cloud",
  groq: "Groq",
  openai: "OpenAI",
  sarvam: "Sarvam",
  deepgram: "Deepgram",
};

const PARTS = [
  { key: "stt_ttfb", label: "End of turn + transcript", tone: "bg-sky-500" },
  { key: "llm_ttfb", label: "LLM first token", tone: "bg-brand-500" },
  { key: "tts_ttfb", label: "TTS first audio", tone: "bg-coral-500" },
] as const;

function fmt(ms: number) {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}

function BenchTable({ title, rows, method, render }: { title: string; rows: BenchRow[]; method: string; render: (r: BenchRow) => string }) {
  const fastest = Math.min(...rows.filter((r) => r.ok && r.ms).map((r) => r.ms!));
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <p className="text-[13px] font-semibold text-ink">{title}</p>
      <ul className="mt-2.5 space-y-1.5">
        {rows.map((r) => (
          <li key={`${r.provider}${r.model ?? r.voice}`} className="flex items-center justify-between gap-3 text-[13.5px]">
            <span className="min-w-0 truncate text-ink-2">{render(r)}</span>
            <span className={cn("shrink-0 font-mono", r.ok ? (r.ms === fastest ? "font-semibold text-brand-700" : "text-ink") : "text-coral-500")}>
              {r.ok && r.ms ? fmt(r.ms) : r.error ?? "failed"}
            </span>
          </li>
        ))}
        {!rows.length ? <li className="text-[13px] text-faint">No provider with a key on this server.</li> : null}
      </ul>
      <p className="mt-3 text-[11.5px] leading-relaxed text-faint">{method}</p>
    </div>
  );
}

export function LatencyCalculator() {
  const { data: latency } = useLatency();
  const [bench, setBench] = useState<Bench | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [llmPick, setLlmPick] = useState<string>("live");

  useEffect(() => {
    let alive = true;
    fetch(`${API_URL}/api/public/benchmark`)
      .then((r) => r.json())
      .then((d) => alive && d.result && setBench(d.result))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  const run = async () => {
    setRunning(true);
    setError("");
    try {
      const r = await fetch(`${API_URL}/api/public/benchmark`, { method: "POST" });
      if (!r.ok) throw new Error(r.status === 429 ? "Benchmark limit reached; try again in a few minutes." : `Failed (${r.status}).`);
      setBench((await r.json()).result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't reach the server.");
    } finally {
      setRunning(false);
    }
  };

  const med = latency?.median_ms ?? {};
  const haveLive = PARTS.every((p) => med[p.key]);
  const liveLlm = med.llm_ttfb ?? 0;
  const swapped = bench?.llm.find((r) => `${r.provider}:${r.model}` === llmPick && r.ok && r.ms);
  // Projection: the measured live total, with the LLM's first-token time swapped for a benchmarked one.
  const parts = PARTS.map((p) => ({ ...p, ms: p.key === "llm_ttfb" && swapped ? swapped.ms! : med[p.key] ?? 0 }));
  const partsSum = parts.reduce((s, p) => s + p.ms, 0);
  const liveTotal = med.user_to_bot ?? 0;
  const overhead = Math.max(0, liveTotal - (med.stt_ttfb ?? 0) - liveLlm - (med.tts_ttfb ?? 0));
  const total = liveTotal ? partsSum + overhead : partsSum;
  const scale = Math.max(total, 2500);

  return (
    <section id="latency" className="border-t border-line-2 bg-wash py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[740px]">
          <p className="eyebrow">Latency, measured</p>
          <h2 className="h-section mt-3">Where the time goes, from real calls.</h2>
          <p className="lead mt-5">
            Every number here is measured on this server: medians from recent voice calls, and a benchmark you can run
            right now against every provider it has a key for. Nothing is quoted from vendor pages.
          </p>
        </Reveal>

        <Reveal className="mt-12 grid grid-cols-1 gap-6 lg:grid-cols-[0.95fr_1.05fr]">
          <div className="card flex flex-col p-6">
            <div className="flex items-center gap-2 text-[13px] font-medium text-muted">
              <Gauge size={16} /> Caller-perceived response time
            </div>
            {haveLive ? (
              <>
                <motion.p
                  key={total}
                  initial={{ opacity: 0.4, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  className="mt-2 text-[48px] font-semibold leading-none tracking-[-0.04em] text-ink"
                >
                  {(total / 1000).toFixed(2)}
                  <span className="ml-1 text-[22px] text-muted">s</span>
                </motion.p>
                <p className="mt-2 text-[13.5px] text-muted">
                  {swapped
                    ? `Projected: live medians with ${LABEL[swapped.provider] ?? swapped.provider}'s benchmarked first-token time`
                    : `Median of ${latency?.calls} recent call${latency?.calls === 1 ? "" : "s"} on this server`}
                </p>

                <div className="mt-6 flex h-3.5 overflow-hidden rounded-full bg-line-2">
                  {parts.map((p) => (
                    <motion.span
                      key={p.key}
                      className={cn("h-full", p.tone)}
                      animate={{ width: `${(p.ms / scale) * 100}%` }}
                      transition={{ type: "spring", stiffness: 260, damping: 30 }}
                    />
                  ))}
                  <motion.span className="h-full bg-faint/60" animate={{ width: `${(overhead / scale) * 100}%` }} />
                </div>
                <ul className="mt-5 space-y-2">
                  {parts.map((p) => (
                    <li key={p.key} className="flex items-center justify-between text-[13.5px]">
                      <span className="inline-flex items-center gap-2 text-muted">
                        <span className={cn("size-2 rounded-full", p.tone)} /> {p.label}
                      </span>
                      <span className="font-mono text-ink">{fmt(p.ms)}</span>
                    </li>
                  ))}
                  <li className="flex items-center justify-between text-[13.5px]">
                    <span className="inline-flex items-center gap-2 text-muted">
                      <span className="size-2 rounded-full bg-faint/60" /> Transport, buffering, first sentence
                    </span>
                    <span className="font-mono text-ink">{fmt(overhead)}</span>
                  </li>
                </ul>

                {bench?.llm.some((r) => r.ok) ? (
                  <fieldset className="mt-6 border-t border-line-2 pt-5">
                    <legend className="text-[12.5px] font-medium text-faint">Swap the language model</legend>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {[{ id: "live", label: "As measured on calls" }, ...bench.llm.filter((r) => r.ok).map((r) => ({ id: `${r.provider}:${r.model}`, label: `${LABEL[r.provider] ?? r.provider} · ${fmt(r.ms!)}` }))].map((o) => (
                        <button
                          key={o.id}
                          type="button"
                          onClick={() => setLlmPick(o.id)}
                          aria-pressed={llmPick === o.id}
                          className={cn(
                            "rounded-lg border px-2.5 py-1 text-[13px] font-medium transition-colors",
                            llmPick === o.id ? "border-ink bg-ink text-white" : "border-line bg-white text-ink-2 hover:border-ink/30",
                          )}
                        >
                          {o.label}
                        </button>
                      ))}
                    </div>
                  </fieldset>
                ) : null}
              </>
            ) : (
              <p className="mt-4 text-[15px] leading-relaxed text-muted">
                No voice calls measured yet. Talk to the demo agent at the top of the page, and this fills in with your
                call&apos;s real numbers.
              </p>
            )}
          </div>

          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="text-[15px] font-semibold text-ink">Provider benchmark</p>
                <p className="text-[13px] text-muted">
                  {bench ? `Last run ${new Date(bench.measured_at).toLocaleTimeString()}` : "Not run yet on this server"}
                </p>
              </div>
              <button type="button" onClick={run} disabled={running} className="btn-primary h-10 !px-4 !text-[14px] disabled:opacity-50">
                {running ? <LoaderCircle size={15} className="animate-spin" /> : <FlaskConical size={15} />}
                {running ? "Measuring…" : bench ? "Run again" : "Run benchmark"}
              </button>
            </div>
            {error ? <p className="text-[13.5px] text-coral-500">{error}</p> : null}
            {bench ? (
              <>
                <BenchTable title="LLM · time to first token" rows={bench.llm} method={bench.method.llm} render={(r) => `${LABEL[r.provider] ?? r.provider} · ${r.model}`} />
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <BenchTable title="TTS · one-shot synthesis" rows={bench.tts} method={bench.method.tts} render={(r) => `${LABEL[r.provider] ?? r.provider} · ${r.voice}`} />
                  <BenchTable title="STT · one-shot transcription" rows={bench.stt} method={bench.method.stt} render={(r) => `${LABEL[r.provider] ?? r.provider} · ${r.model}`} />
                </div>
                <p className="text-[12px] text-faint">Test sentence: “{bench.sentence}”</p>
              </>
            ) : (
              <p className="rounded-xl border border-dashed border-line p-6 text-center text-[14px] text-muted">
                The benchmark times every LLM, voice and speech-to-text provider this server has a key for, using the demo
                agent&apos;s real prompt. It takes several seconds.
              </p>
            )}
          </div>
        </Reveal>
      </div>
    </section>
  );
}
