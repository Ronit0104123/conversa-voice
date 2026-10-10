"use client";

import { AudioLines, Brain, Check, LoaderCircle, Mic, Play, type LucideIcon } from "lucide-react";
import { useRef, useState } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { useCatalog } from "@/lib/publicData";
import type { ProviderEntry } from "@/lib/types";
import { API_URL, cn } from "@/lib/utils";

type Stage = "stt" | "llm" | "tts";

const STAGES: { id: Stage; icon: LucideIcon; title: string }[] = [
  { id: "stt", icon: Mic, title: "Speech-to-text" },
  { id: "llm", icon: Brain, title: "Language model" },
  { id: "tts", icon: AudioLines, title: "Text-to-speech" },
];

// Voices the playground can synthesize right here (REST APIs on this server).
const PREVIEWABLE: Record<string, "sarvam" | "deepgram"> = { sarvam: "sarvam", deepgram: "deepgram" };
const PREVIEW_LINE = "Hi, I'm your voice agent. How can I help you today?";

function VoicePreview({ provider, voice, label }: { provider: "sarvam" | "deepgram"; voice: string; label: string }) {
  const [state, setState] = useState<"idle" | "loading" | "playing" | "error">("idle");
  const url = useRef<string | null>(null);

  const play = async () => {
    try {
      if (!url.current) {
        setState("loading");
        const r = await fetch(`${API_URL}/api/playground/tts`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: PREVIEW_LINE, provider, voice }),
        });
        if (!r.ok) throw new Error();
        url.current = URL.createObjectURL(await r.blob());
      }
      const audio = new Audio(url.current);
      audio.onended = () => setState("idle");
      setState("playing");
      await audio.play();
    } catch {
      setState("error");
    }
  };

  return (
    <button
      type="button"
      onClick={play}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12.5px] transition-colors",
        state === "playing" ? "border-brand-500 bg-brand-50 text-brand-800" : "border-line bg-white text-ink-2 hover:border-ink/30",
      )}
      title={state === "error" ? "Preview unavailable" : `Hear ${label}`}
    >
      {state === "loading" ? <LoaderCircle size={11} className="animate-spin" /> : <Play size={11} />}
      {label}
    </button>
  );
}

function Detail({ stage, p }: { stage: Stage; p: ProviderEntry }) {
  const previewAs = stage === "tts" ? PREVIEWABLE[p.id] : undefined;
  const voices = (p.voices ?? []).filter((v) => p.id !== "deepgram" || v.id.startsWith("aura"));
  return (
    <div className="rounded-xl border border-line bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-[16px] font-semibold text-ink">{p.label}</h4>
        <span className={cn("chip !py-0.5 text-[12px]", p.key_present ? "!border-brand-200 !bg-brand-50 !text-brand-800" : "")}>
          {p.key_present ? <Check size={12} /> : null}
          {p.key_present ? "Configured on this server" : "No key on this server"}
        </span>
      </div>
      <dl className="mt-4 grid grid-cols-1 gap-3 text-[14px] sm:grid-cols-2">
        {p.latency ? (
          <div>
            <dt className="text-[12px] font-medium text-faint">Latency</dt>
            <dd className="mt-0.5 leading-relaxed text-ink-2">{p.latency}</dd>
          </div>
        ) : null}
        {p.free_tier ? (
          <div>
            <dt className="text-[12px] font-medium text-faint">Free tier</dt>
            <dd className="mt-0.5 leading-relaxed text-ink-2">{p.free_tier}</dd>
          </div>
        ) : null}
      </dl>
      {p.models.length ? (
        <div className="mt-4">
          <p className="text-[12px] font-medium text-faint">Models</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {p.models.map((m) => (
              <span key={m.id} className={cn("rounded-md border px-2 py-0.5 font-mono text-[12px]", m.id === p.default_model ? "border-ink text-ink" : "border-line-2 bg-wash text-ink-2")}>
                {m.id}
              </span>
            ))}
          </div>
        </div>
      ) : null}
      {p.languages.length ? (
        <div className="mt-4">
          <p className="text-[12px] font-medium text-faint">Languages</p>
          <p className="mt-1 font-mono text-[12.5px] text-ink-2">{p.languages.join(" · ")}</p>
        </div>
      ) : null}
      {voices.length ? (
        <div className="mt-4">
          <p className="text-[12px] font-medium text-faint">
            Voices {previewAs ? <span className="font-normal">· tap to hear</span> : <span className="font-normal">· any voice ID from the provider</span>}
          </p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {voices.slice(0, previewAs ? 14 : 4).map((v) =>
              previewAs ? (
                <VoicePreview key={v.id} provider={previewAs} voice={v.id} label={v.label} />
              ) : (
                <span key={v.id} className="rounded-md border border-line-2 bg-wash px-2 py-0.5 font-mono text-[12px] text-ink-2">
                  {v.label || v.id}
                </span>
              ),
            )}
          </div>
        </div>
      ) : null}
      {p.notes ? <p className="mt-4 border-t border-line-2 pt-3 text-[13px] leading-relaxed text-muted">{p.notes}</p> : null}
    </div>
  );
}

export function Providers() {
  const { data: catalog, error } = useCatalog();
  const [stage, setStage] = useState<Stage>("tts");
  const [picked, setPicked] = useState<Record<Stage, string>>({ stt: "deepgram_flux", llm: "ollama", tts: "sarvam" });

  const list = catalog?.[stage] ?? [];
  const current = list.find((p) => p.id === picked[stage]) ?? list[0];

  return (
    <section id="providers" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x">
        <div className="grid grid-cols-1 gap-12 lg:grid-cols-[0.75fr_1.25fr] lg:gap-16">
          <Reveal>
            <p className="eyebrow">Providers</p>
            <h2 className="h-section mt-3">Mix and match the stack.</h2>
            <p className="lead mt-5">
              Each stage is a separate choice per agent: the recognizer that suits your callers&apos; language, the model
              that fits your latency and budget, the voice that fits the brand.
            </p>
            <p className="mt-6 text-[15px] leading-relaxed text-muted">
              This list is the live catalog the Studio uses. Keys stay in the server&apos;s environment, never in agent
              configs. Built on{" "}
              <a
                href="https://github.com/pipecat-ai/pipecat"
                target="_blank"
                rel="noreferrer"
                className="font-medium text-ink underline decoration-line underline-offset-4 hover:decoration-ink"
              >
                Pipecat
              </a>
              , the open-source framework for real-time voice agents.
            </p>
          </Reveal>

          <Reveal className="card p-5 sm:p-6">
            <div className="flex gap-1 overflow-x-auto" role="tablist" aria-label="Stage">
              {STAGES.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  role="tab"
                  aria-selected={stage === s.id}
                  onClick={() => setStage(s.id)}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-2 rounded-full px-3.5 py-2 text-[14px] font-medium transition-colors",
                    stage === s.id ? "bg-ink text-white" : "text-muted hover:bg-line-2 hover:text-ink",
                  )}
                >
                  <s.icon size={15} /> {s.title}
                </button>
              ))}
            </div>

            {error ? (
              <p className="mt-6 text-[14px] text-muted">The live catalog needs the backend running.</p>
            ) : !catalog ? (
              <p className="mt-6 text-[14px] text-faint">Loading providers…</p>
            ) : (
              <>
                <div className="mt-5 flex flex-wrap gap-2" role="radiogroup" aria-label="Provider">
                  {list.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      role="radio"
                      aria-checked={current?.id === p.id}
                      onClick={() => setPicked((x) => ({ ...x, [stage]: p.id }))}
                      className={cn(
                        "inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-[14px] font-medium transition-colors",
                        current?.id === p.id ? "border-ink bg-ink text-white" : "border-line bg-white text-ink-2 hover:border-ink/30",
                      )}
                    >
                      <span className={cn("size-1.5 rounded-full", p.key_present ? "bg-brand-400" : "bg-line")} />
                      {p.label}
                    </button>
                  ))}
                </div>
                <div className="mt-4">{current ? <Detail stage={stage} p={current} /> : null}</div>
              </>
            )}
          </Reveal>
        </div>
      </div>
    </section>
  );
}
