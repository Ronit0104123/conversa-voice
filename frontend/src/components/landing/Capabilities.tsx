import {
  Activity,
  AudioLines,
  Brain,
  ChevronDown,
  GitBranch,
  Hand,
  Mic,
  Phone,
  PhoneCall,
  Variable,
  Webhook,
  type LucideIcon,
} from "lucide-react";
import type { ReactNode } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { cn } from "@/lib/utils";

function CardTitle({ icon: Icon, title, body }: { icon: LucideIcon; title: string; body: ReactNode }) {
  return (
    <div>
      <div className="flex items-center gap-2.5">
        <Icon size={18} className="shrink-0 text-brand-700" />
        <h3 className="text-[17px] font-semibold tracking-tight text-ink">{title}</h3>
      </div>
      <p className="mt-2 text-[15px] leading-relaxed text-muted">{body}</p>
    </div>
  );
}

/** A static picture of the Studio's model picker. */
function ModelPicker() {
  const rows = [
    { icon: Mic, label: "Speech-to-text", value: "Deepgram Flux", note: "turn detection built in" },
    { icon: Brain, label: "Language model", value: "gpt-oss-120b", note: "Ollama Cloud · reasoning low" },
    { icon: AudioLines, label: "Voice", value: "Sarvam Bulbul v3 · Priya", note: "en-IN · 1.0×" },
  ];
  return (
    <div className="space-y-2">
      {rows.map((r) => (
        <div key={r.label} className="flex items-center gap-3 rounded-xl border border-line bg-white px-3.5 py-2.5">
          <r.icon size={16} className="shrink-0 text-faint" />
          <span className="min-w-0 flex-1">
            <span className="block text-[11.5px] text-faint">{r.label}</span>
            <span className="block truncate text-[14px] font-medium text-ink">{r.value}</span>
            <span className="block truncate text-[12px] text-muted">{r.note}</span>
          </span>
          <ChevronDown size={15} className="shrink-0 text-faint" />
        </div>
      ))}
    </div>
  );
}

function Code({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <pre
      className={cn(
        "scrollbar-thin overflow-x-auto rounded-xl border border-line-2 bg-wash p-4 font-mono text-[12.5px] leading-[1.7] text-ink-2",
        className,
      )}
    >
      {children}
    </pre>
  );
}

const V = ({ children }: { children: ReactNode }) => <span className="rounded bg-brand-100 px-1 text-brand-800">{children}</span>;
const K = ({ children }: { children: ReactNode }) => <span className="text-brand-700">{children}</span>;

/** Example per-turn latency, split by pipeline stage (illustrative, not a benchmark). */
const TURNS = [
  { stt: 0.35, llm: 1.2, tts: 0.4 },
  { stt: 0.3, llm: 1.05, tts: 0.35 },
  { stt: 0.4, llm: 1.45, tts: 0.4 },
];
const STAGES = [
  { key: "stt", label: "End of turn", tone: "bg-sky-500" },
  { key: "llm", label: "LLM first token", tone: "bg-brand-500" },
  { key: "tts", label: "TTS first audio", tone: "bg-amber-500" },
] as const;

function CallLog() {
  const max = 2.6;
  return (
    <div className="self-start rounded-xl border border-line bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-faint">
        <span className="font-medium uppercase tracking-wider">Example call · 3 turns</span>
        <span className="font-mono">tool_used · 1:42</span>
      </div>
      <div className="mt-4 space-y-2.5">
        {TURNS.map((t, i) => {
          const total = t.stt + t.llm + t.tts;
          return (
            <div key={i} className="grid grid-cols-[44px_1fr_44px] items-center gap-3">
              <span className="font-mono text-[12px] text-faint">turn {i + 1}</span>
              <div className="flex h-2.5 overflow-hidden rounded-full bg-line-2" style={{ width: `${(total / max) * 100}%` }}>
                {STAGES.map((s) => (
                  <span key={s.key} className={s.tone} style={{ width: `${(t[s.key] / total) * 100}%` }} />
                ))}
              </div>
              <span className="text-right font-mono text-[12px] text-ink-2">{total.toFixed(1)}s</span>
            </div>
          );
        })}
      </div>
      <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1.5 text-[12px] text-muted">
        {STAGES.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1.5">
            <span className={cn("size-2 rounded-full", s.tone)} /> {s.label}
          </span>
        ))}
      </div>
    </div>
  );
}

const TURN_PARAMS = ["interruption_min_words: 2", "end_of_turn: auto", "mute_during_tool_calls", "vad_confidence: 0.7"];

const DEPLOY = [
  { icon: Phone, title: "Phone numbers", body: "Map a Twilio number to an agent and inbound calls reach it." },
  { icon: GitBranch, title: "Versioned configs", body: "Every save is a new version, and each call records which one answered." },
  { icon: Webhook, title: "Post-call webhook", body: "Send the transcript, stages, latency and usage to your system when a call ends." },
];

export function Capabilities() {
  return (
    <section id="product" className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">Build any voice agent</p>
          <h2 className="h-section mt-3">
            One config. <span className="text-muted">Every part of the call is yours to change.</span>
          </h2>
          <p className="lead mt-5 max-w-[620px]">
            An agent in Conversa is a single document: models, prompt, turn-taking, tools and call rules. The Studio
            edits it, and the runtime builds a fresh pipeline from it for every call.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 lg:grid-cols-3">
          <Reveal className="card grid grid-cols-1 gap-8 p-7 sm:p-8 md:grid-cols-[0.9fr_1.1fr] lg:col-span-2">
            <CardTitle
              icon={AudioLines}
              title="Pick every model"
              body="Speech-to-text, LLM and voice are chosen per agent, with language, keyterms, temperature, voice and speed. Switching providers is a dropdown, not a rewrite."
            />
            <div className="rounded-2xl border border-line-2 bg-wash p-3 sm:p-4">
              <ModelPicker />
            </div>
          </Reveal>

          <Reveal delay={0.05} className="card flex flex-col p-7 sm:p-8">
            <CardTitle
              icon={Hand}
              title="Interruptions you can tune"
              body="Decide whether callers can cut in, how many words it takes, and how the agent knows a caller has finished."
            />
            <div className="mt-6 flex flex-wrap gap-2">
              {TURN_PARAMS.map((p) => (
                <code key={p} className="rounded-md border border-line bg-wash px-2 py-0.5 font-mono text-[12px] text-ink-2">
                  {p}
                </code>
              ))}
            </div>
            <a href="#turns" className="mt-auto pt-6 text-[14px] font-medium text-brand-700 hover:text-brand-800">
              See how turn-taking works →
            </a>
          </Reveal>

          <Reveal className="card p-7 sm:p-8">
            <CardTitle icon={Webhook} title="Tools are webhooks" body="Describe a function and its parameters. When the LLM calls it, Conversa POSTs to your URL and reads back the JSON." />
            <Code className="mt-6">
              <K>POST</K> https://api.example.com/orders{"\n"}
              {"{"}{"\n"}
              {"  "}<K>&quot;tool&quot;</K>: &quot;order_status&quot;,{"\n"}
              {"  "}<K>&quot;arguments&quot;</K>: {"{"}{"\n"}
              {"    "}&quot;order_id&quot;: &quot;A-1042&quot;{"\n"}
              {"  "}{"}"}{"\n"}
              {"}"}
            </Code>
          </Reveal>

          <Reveal delay={0.05} className="card p-7 sm:p-8">
            <CardTitle
              icon={Variable}
              title="Prompt with variables"
              body="Write instructions once and fill in per-call details from the call request, plus a knowledge block for FAQs and policies."
            />
            <Code className="mt-6 whitespace-pre-wrap">
              You are <V>{"{{agent_name}}"}</V> from <V>{"{{company}}"}</V>. Greet <V>{"{{customer_name}}"}</V> and help with their
              order. Today is <V>{"{{today}}"}</V>.
            </Code>
          </Reveal>

          <Reveal delay={0.1} className="card p-7 sm:p-8">
            <CardTitle
              icon={PhoneCall}
              title="Test in the browser"
              body="Call any agent straight from the editor. Watch the transcript, tool calls and per-turn latency as you talk, then change a setting and call again."
            />
          </Reveal>

          <Reveal className="card grid grid-cols-1 gap-8 p-7 sm:p-8 md:grid-cols-[0.9fr_1.1fr] lg:col-span-2">
            <CardTitle
              icon={Activity}
              title="Every call, stage by stage"
              body="Each call is logged with its transcript, stage codes, outcome, latency split by STT, LLM and TTS, token and character usage, and an estimated cost."
            />
            <CallLog />
          </Reveal>

          <Reveal delay={0.05} className="card p-7 sm:p-8">
            <ul className="space-y-6">
              {DEPLOY.map((d) => (
                <li key={d.title}>
                  <CardTitle icon={d.icon} title={d.title} body={d.body} />
                </li>
              ))}
            </ul>
          </Reveal>
        </div>
      </div>
    </section>
  );
}
