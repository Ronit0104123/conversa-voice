"use client";

import {
  Activity,
  AudioLines,
  Brain,
  GitBranch,
  Hand,
  LoaderCircle,
  Mic,
  Phone,
  PhoneCall,
  Send,
  Variable,
  Webhook,
  type LucideIcon,
} from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { useCatalog, useLatency } from "@/lib/publicData";
import { API_URL, cn } from "@/lib/utils";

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

// ── Model picker (live catalog) ───────────────────────────────────────────────

function ModelPicker() {
  const { data: catalog } = useCatalog();
  const [pick, setPick] = useState({ stt: "deepgram_flux", llm: "ollama", tts: "sarvam", voice: "priya", model: "gpt-oss:120b-cloud" });

  const rows: { key: "stt" | "llm" | "tts"; icon: LucideIcon; label: string }[] = [
    { key: "stt", icon: Mic, label: "Speech-to-text" },
    { key: "llm", icon: Brain, label: "Language model" },
    { key: "tts", icon: AudioLines, label: "Voice" },
  ];
  const tts = catalog?.tts.find((p) => p.id === pick.tts);
  const llm = catalog?.llm.find((p) => p.id === pick.llm);
  const selectCls = "h-9 w-full min-w-0 rounded-lg border border-line bg-white px-2.5 text-[13.5px] font-medium text-ink";

  return (
    <div className="space-y-2">
      {rows.map((r) => (
        <div key={r.key} className="rounded-xl border border-line bg-white px-3.5 py-2.5">
          <span className="flex items-center gap-2 text-[11.5px] text-faint">
            <r.icon size={13} /> {r.label}
          </span>
          <div className={cn("mt-1.5 grid gap-1.5", r.key !== "stt" && "grid-cols-2")}>
            <select
              aria-label={`${r.label} provider`}
              className={selectCls}
              value={pick[r.key]}
              onChange={(e) => {
                const id = e.target.value;
                const entry = catalog?.[r.key].find((p) => p.id === id);
                setPick((p) => ({
                  ...p,
                  [r.key]: id,
                  ...(r.key === "tts" ? { voice: entry?.default_voice ?? entry?.voices?.[0]?.id ?? "" } : {}),
                  ...(r.key === "llm" ? { model: entry?.default_model ?? entry?.models[0]?.id ?? "" } : {}),
                }));
              }}
            >
              {(catalog?.[r.key] ?? [{ id: pick[r.key], label: pick[r.key] }]).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
            {r.key === "llm" ? (
              <select aria-label="Model" className={selectCls} value={pick.model} onChange={(e) => setPick((p) => ({ ...p, model: e.target.value }))}>
                {(llm?.models ?? [{ id: pick.model, label: pick.model }]).map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.id}
                  </option>
                ))}
              </select>
            ) : null}
            {r.key === "tts" ? (
              <select aria-label="Voice" className={selectCls} value={pick.voice} onChange={(e) => setPick((p) => ({ ...p, voice: e.target.value }))}>
                {(tts?.voices?.length ? tts.voices : [{ id: pick.voice, label: pick.voice || "default" }]).map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </select>
            ) : null}
          </div>
        </div>
      ))}
      <pre className="scrollbar-thin overflow-x-auto rounded-xl border border-line-2 bg-white p-3 font-mono text-[11.5px] leading-[1.6] text-ink-2">
        {`"stt": { "provider": "${pick.stt}" },\n"llm": { "provider": "${pick.llm}", "model": "${pick.model}" },\n"tts": { "provider": "${pick.tts}", "voice": "${pick.voice}" }`}
      </pre>
    </div>
  );
}

// ── Prompt with variables ─────────────────────────────────────────────────────

const PROMPT = "You are {{agent_name}} from {{company}}. Greet {{customer_name}} by name and help with order {{order_id}}. Today is {{today}}.";

function PromptVariables() {
  const today = useMemo(() => new Date().toLocaleDateString("en-IN", { weekday: "long", month: "long", day: "numeric" }), []);
  const [vars, setVars] = useState({ agent_name: "Ava", company: "Acme Store", customer_name: "Priya", order_id: "A-1042" });
  const values: Record<string, string> = { ...vars, today };
  const parts = PROMPT.split(/(\{\{\w+\}\})/g);

  return (
    <div className="mt-6 space-y-3">
      <div className="grid grid-cols-2 gap-2">
        {(Object.keys(vars) as (keyof typeof vars)[]).map((k) => (
          <label key={k} className="block">
            <span className="font-mono text-[11px] text-faint">{`{{${k}}}`}</span>
            <input
              value={vars[k]}
              onChange={(e) => setVars((v) => ({ ...v, [k]: e.target.value.slice(0, 40) }))}
              className="mt-0.5 h-8 w-full rounded-lg border border-line bg-white px-2 text-[13px] text-ink outline-none focus:border-ink"
            />
          </label>
        ))}
      </div>
      <p className="rounded-xl border border-line-2 bg-wash p-3.5 text-[13.5px] leading-[1.65] text-ink-2">
        {parts.map((p, i) => {
          const m = p.match(/^\{\{(\w+)\}\}$/);
          return m ? (
            <span key={i} className="rounded bg-brand-100 px-1 text-brand-800">
              {values[m[1]] || p}
            </span>
          ) : (
            <span key={i}>{p}</span>
          );
        })}
      </p>
    </div>
  );
}

// ── Webhook tool, called for real ─────────────────────────────────────────────

/** Times a request outside render (event handlers only). */
async function timedPost(url: string, body: unknown): Promise<{ ms: number; json: unknown }> {
  const t0 = performance.now();
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const json = await r.json();
  return { ms: Math.round(performance.now() - t0), json };
}

function LiveToolCall() {
  const [state, setState] = useState<{ busy: boolean; ms: number | null; body: string }>({ busy: false, ms: null, body: "" });
  const request = { tool: "check_availability", arguments: { time_of_day: "morning" } };

  const send = async () => {
    setState({ busy: true, ms: null, body: "" });
    try {
      const { ms, json } = await timedPost(`${API_URL}/api/demo-tools/check_availability`, request);
      setState({ busy: false, ms, body: JSON.stringify(json, null, 2) });
    } catch {
      setState({ busy: false, ms: null, body: "// The backend isn't reachable right now." });
    }
  };

  return (
    <div className="mt-6 space-y-2">
      <pre className="scrollbar-thin overflow-x-auto rounded-xl border border-line-2 bg-wash p-3.5 font-mono text-[12px] leading-[1.65] text-ink-2">
        <span className="text-brand-700">POST</span> /api/demo-tools/check_availability{"\n"}
        {JSON.stringify(request, null, 2)}
      </pre>
      <button type="button" onClick={send} disabled={state.busy} className="btn-primary h-9 !px-3.5 !text-[13px] disabled:opacity-50">
        {state.busy ? <LoaderCircle size={14} className="animate-spin" /> : <Send size={14} />} Send it
      </button>
      {state.body ? (
        <div>
          <p className="mt-1 text-[12px] text-faint">
            Response{state.ms != null ? <span className="font-mono"> · {state.ms} ms</span> : null} — this is what the model reads back:
          </p>
          <pre className="scrollbar-thin mt-1.5 max-h-[200px] overflow-auto rounded-xl border border-brand-200 bg-brand-50/50 p-3.5 font-mono text-[12px] leading-[1.6] text-ink-2">
            {state.body}
          </pre>
        </div>
      ) : null}
    </div>
  );
}

// ── Call log: the latest real call on this server ────────────────────────────

const STAGES = [
  { key: "stt_ttfb", label: "End of turn", tone: "bg-sky-500" },
  { key: "llm_ttfb", label: "LLM first token", tone: "bg-brand-500" },
  { key: "tts_ttfb", label: "TTS first audio", tone: "bg-coral-500" },
] as const;

function CallLog() {
  const { data } = useLatency();
  const [hover, setHover] = useState(0);
  const call = data?.latest_call;
  if (!call || !call.turns_ms.length) {
    return (
      <div className="self-start rounded-xl border border-dashed border-line p-5 text-[14px] leading-relaxed text-muted">
        No voice call recorded yet. Talk to the demo agent at the top of the page; your call&apos;s per-turn timings
        show up here.
      </div>
    );
  }
  const max = Math.max(...call.turns_ms, 1);
  const turn = Math.min(hover, call.turns_ms.length - 1);
  const mins = call.duration_secs ? `${Math.floor(call.duration_secs / 60)}:${String(Math.round(call.duration_secs % 60)).padStart(2, "0")}` : "";
  return (
    <div className="self-start rounded-xl border border-line bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-faint">
        <span className="font-medium uppercase tracking-wider">Latest call on this server</span>
        <span className="font-mono">
          {call.outcome ?? "in progress"}
          {mins ? ` · ${mins}` : ""}
        </span>
      </div>
      <div className="mt-4 space-y-1">
        {call.turns_ms.map((ms, i) => (
          <button
            type="button"
            key={i}
            onMouseEnter={() => setHover(i)}
            onFocus={() => setHover(i)}
            onClick={() => setHover(i)}
            className={cn("grid w-full grid-cols-[44px_1fr_56px] items-center gap-3 rounded-lg px-1 py-1", turn === i && "bg-wash")}
          >
            <span className="text-left font-mono text-[12px] text-faint">turn {i + 1}</span>
            <span className="h-2.5 rounded-full bg-ink/80" style={{ width: `${(ms / max) * 100}%` }} />
            <span className="text-right font-mono text-[12px] text-ink-2">{(ms / 1000).toFixed(2)}s</span>
          </button>
        ))}
      </div>
      <div className="mt-3 rounded-lg border border-line-2 p-3 text-[12.5px]">
        <p className="text-muted">
          Turn {turn + 1}: <span className="font-mono text-ink">{call.turns_ms[turn]} ms</span> from the end of the
          caller&apos;s sentence to the agent&apos;s first audio. Call-wide stage medians:
        </p>
        <div className="mt-2 grid grid-cols-3 gap-2">
          {STAGES.map((s) => (
            <span key={s.key} className="flex flex-col">
              <span className="inline-flex items-center gap-1.5 text-faint">
                <span className={cn("size-2 rounded-full", s.tone)} /> {s.label}
              </span>
              <span className="font-mono text-ink">{call.stages_ms[s.key] != null ? `${call.stages_ms[s.key]} ms` : "—"}</span>
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

const TURN_PARAMS = ["interruption_min_words: 2", "end_of_turn: auto", "mute_during_tool_calls", "vad_confidence: 0.7"];

const DEPLOY = [
  { icon: Phone, title: "Phone numbers", body: "Assign numbers to an agent in the Studio and the runtime routes inbound calls to it through Pipecat's Twilio, Telnyx or Plivo transports. Not yet tried on a live number; the demo here runs in the browser." },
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
            An agent is a single document: models, prompt, turn-taking, tools and call rules. The Studio edits it, and
            the runtime builds a fresh pipeline from it for every call. Everything below is live — try it.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 lg:grid-cols-3">
          <Reveal className="card grid grid-cols-1 gap-8 p-7 sm:p-8 md:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)] lg:col-span-2">
            <CardTitle
              icon={AudioLines}
              title="Pick every model"
              body="Speech-to-text, LLM and voice are chosen per agent from the live provider catalog. Switching providers is a dropdown, not a rewrite."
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
                <a key={p} href="#turns" className="rounded-md border border-line bg-wash px-2 py-0.5 font-mono text-[12px] text-ink-2 hover:border-ink/30">
                  {p}
                </a>
              ))}
            </div>
            <a href="#turns" className="mt-auto pt-6 text-[14px] font-medium text-brand-700 hover:text-brand-800">
              Try the turn-taking simulator →
            </a>
          </Reveal>

          <Reveal className="card p-7 sm:p-8">
            <CardTitle icon={Webhook} title="Tools are webhooks" body="Describe a function and its parameters. When the LLM calls it, Conversa POSTs to your URL and reads back the JSON." />
            <LiveToolCall />
          </Reveal>

          <Reveal delay={0.05} className="card p-7 sm:p-8">
            <CardTitle
              icon={Variable}
              title="Prompt with variables"
              body="Write instructions once and fill in per-call details from the call request. Edit the values:"
            />
            <PromptVariables />
          </Reveal>

          <Reveal delay={0.1} className="card flex flex-col p-7 sm:p-8">
            <CardTitle
              icon={PhoneCall}
              title="Test in the browser"
              body="Call any agent straight from the editor. Watch the transcript, tool calls and per-turn latency as you talk, then change a setting and call again."
            />
            <a href="#try" className="mt-auto pt-6 text-[14px] font-medium text-brand-700 hover:text-brand-800">
              Call the demo agent →
            </a>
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
