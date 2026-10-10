import { AudioLines, Brain, Mic, type LucideIcon } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

type Provider = { name: string; note: string };

const GROUPS: { icon: LucideIcon; stage: string; title: string; providers: Provider[] }[] = [
  {
    icon: Mic,
    stage: "STT",
    title: "Speech-to-text",
    providers: [
      { name: "Deepgram Flux", note: "Built-in turn detection" },
      { name: "Deepgram Nova-3", note: "Pairs with Smart Turn" },
      { name: "Sarvam Saaras", note: "Hindi and Indian languages" },
    ],
  },
  {
    icon: Brain,
    stage: "LLM",
    title: "Language model",
    providers: [
      { name: "Ollama Cloud", note: "gpt-oss-120b, free default" },
      { name: "Groq", note: "Low-latency open models" },
      { name: "OpenAI", note: "GPT models" },
      { name: "Anthropic", note: "Claude models" },
      { name: "Google", note: "Gemini models" },
    ],
  },
  {
    icon: AudioLines,
    stage: "TTS",
    title: "Text-to-speech",
    providers: [
      { name: "Sarvam Bulbul", note: "Indian English and Hindi voices" },
      { name: "Deepgram Aura-2", note: "English voices" },
      { name: "Deepgram Flux TTS", note: "Streams as the LLM writes" },
      { name: "Cartesia Sonic", note: "Very fast first audio" },
      { name: "ElevenLabs", note: "Any voice ID" },
      { name: "Inworld", note: "Any voice ID" },
    ],
  },
];

export function Providers() {
  return (
    <section id="providers" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x">
        <div className="grid grid-cols-1 gap-12 lg:grid-cols-[0.8fr_1.2fr] lg:gap-16">
          <Reveal>
            <p className="eyebrow">Providers</p>
            <h2 className="h-section mt-3">Mix and match the stack.</h2>
            <p className="lead mt-5">
              Each stage is a separate choice, so you can use the most accurate recognizer for your callers, the
              fastest model you can afford and the voice that fits your brand.
            </p>
            <p className="mt-6 text-[15px] leading-relaxed text-muted">
              Keys stay in your environment, never in agent configs. Built on{" "}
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

          <div className="space-y-4">
            {GROUPS.map((g, i) => (
              <Reveal key={g.stage} delay={i * 0.05} className="card p-5 sm:p-6">
                <div className="flex items-center gap-2.5">
                  <g.icon size={17} className="text-brand-700" />
                  <h3 className="text-[15px] font-semibold text-ink">{g.title}</h3>
                  <span className="font-mono text-[11px] text-faint">{g.stage}</span>
                </div>
                <ul className="mt-4 flex flex-wrap gap-2">
                  {g.providers.map((p) => (
                    <li key={p.name} className="chip max-w-full flex-wrap !gap-x-1.5 !gap-y-0 !rounded-lg !py-1.5">
                      <span className="text-ink">{p.name}</span>
                      <span className="font-normal text-faint">· {p.note}</span>
                    </li>
                  ))}
                </ul>
              </Reveal>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
