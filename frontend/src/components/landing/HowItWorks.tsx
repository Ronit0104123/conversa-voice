"use client";

import { ArrowUpRight, PhoneCall, Rocket, SlidersHorizontal, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { useTemplates } from "@/lib/publicData";
import { cn, scrollToId } from "@/lib/utils";

type Step = { icon: LucideIcon; n: string; title: string; body: string; meta: string };

const STEPS: Step[] = [
  {
    icon: SlidersHorizontal,
    n: "01",
    title: "Configure",
    body: "Start from a template or a blank agent. Choose the models, write the prompt and first message, set turn-taking and call rules, and add webhook tools. The whole agent is one versioned JSON document.",
    meta: "Every save is a new version",
  },
  {
    icon: PhoneCall,
    n: "02",
    title: "Test",
    body: "Call the agent from the editor over WebRTC. You hear the real pipeline and see the transcript, each tool call and the latency of every turn as it happens.",
    meta: "Browser test calls, no phone needed",
  },
  {
    icon: Rocket,
    n: "03",
    title: "Deploy",
    body: "Attach a phone number, point the post-call webhook at your system, and review calls in the log with stage codes, latency per stage and estimated cost.",
    meta: "Phone numbers · post-call webhooks · call logs",
  },
];

// The real shape of the post-call webhook body (app/bot.py), with types in place of values.
const WEBHOOK_SAMPLE = `POST <webhooks.post_call_url>
{
  "event": "call.ended",
  "call": {
    "id": string, "agent_id": string, "agent_name": string, "agent_version": number,
    "started_at": iso-datetime, "ended_at": iso-datetime, "channel": "web" | "phone",
    "caller_number": string | null, "outcome": string, "stages": [string, ...],
    "duration_secs": number, "turn_count": number,
    "latency_p50_ms": number, "latency_p95_ms": number,
    "estimated_cost_usd": number | null, "stack": { ... }
  },
  "transcript": [{ "role": "user" | "assistant" | "tool", "text": string, "at": iso-datetime }, ...],
  "stages": [{ "code": string, "at": iso-datetime }, ...],
  "metrics": { "user_to_bot_ms": [number, ...], "p50_ms": number, "stages": { "stt_ttfb": number, ... } },
  "usage": { "llm_prompt_tokens": number, "tts_characters": number, ... },
  "variables": { string: string }
}`;

function Configure() {
  const { data } = useTemplates();
  const t = data?.templates.find((x) => x.id === "appointment_booking") ?? data?.templates[0];
  if (!t) return <p className="text-[14px] text-faint">Loading a real template…</p>;
  const c = t.config;
  // A trimmed view of the actual template document.
  const doc = {
    agent_name: c.agent_name,
    first_message: c.first_message,
    first_message_mode: c.first_message_mode,
    stt: c.stt,
    llm: c.llm,
    tts: c.tts,
    turn_taking: {
      interruptions_enabled: c.turn_taking.interruptions_enabled,
      interruption_min_words: c.turn_taking.interruption_min_words,
      end_of_turn: c.turn_taking.end_of_turn,
      eot_threshold: c.turn_taking.eot_threshold,
    },
    call: { idle_timeout_secs: c.call.idle_timeout_secs, max_reply_words: c.call.max_reply_words },
    tools: c.tools.map((x) => ({ name: x.name, url: x.url.replace(/^https?:\/\/[^/]+/, "…") })),
  };
  return (
    <div>
      <p className="mb-2 text-[12.5px] text-muted">
        The <span className="font-medium text-ink">{t.name}</span> template, as stored (trimmed):
      </p>
      <pre className="scrollbar-thin max-h-[380px] overflow-auto rounded-xl border border-line-2 bg-wash p-4 font-mono text-[12px] leading-[1.65] text-ink-2">
        {JSON.stringify(doc, null, 2)}
      </pre>
    </div>
  );
}

function Test() {
  return (
    <div className="flex h-full flex-col justify-center gap-4 rounded-xl border border-dashed border-line p-6 text-center">
      <p className="text-[15px] leading-relaxed text-muted">
        The live demo at the top of this page is exactly this step: a browser call into the same runtime, showing the
        transcript, tool calls and per-turn latency.
      </p>
      <div className="flex flex-wrap justify-center gap-2">
        <button type="button" onClick={() => scrollToId("try")} className="btn-primary h-10 !px-4 !text-[14px]">
          <PhoneCall size={15} /> Call the demo agent
        </button>
        <Link href="/studio" className="btn-ghost h-10 !px-4 !text-[14px]">
          Test any agent in the Studio <ArrowUpRight size={15} />
        </Link>
      </div>
    </div>
  );
}

function Deploy() {
  return (
    <div>
      <p className="mb-2 text-[12.5px] text-muted">The body your system receives after each call (field types shown):</p>
      <pre className="scrollbar-thin max-h-[380px] overflow-auto rounded-xl border border-line-2 bg-wash p-4 font-mono text-[12px] leading-[1.65] text-ink-2">
        {WEBHOOK_SAMPLE}
      </pre>
    </div>
  );
}

export function HowItWorks() {
  const [step, setStep] = useState(0);
  return (
    <section id="how" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">How it works</p>
          <h2 className="h-section mt-3">
            Configure, test, deploy. <span className="text-muted">Then tune from real calls.</span>
          </h2>
        </Reveal>

        <Reveal className="mt-12 grid grid-cols-1 gap-5 lg:grid-cols-[0.9fr_1.1fr]">
          <ol className="space-y-3" role="tablist" aria-label="Steps">
            {STEPS.map((s, i) => (
              <li key={s.n}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={step === i}
                  onClick={() => setStep(i)}
                  className={cn(
                    "card flex w-full gap-4 p-5 text-left transition-colors",
                    step === i ? "!border-ink" : "hover:border-ink/30",
                  )}
                >
                  <span
                    className={cn(
                      "grid h-10 w-10 shrink-0 place-items-center rounded-xl transition-colors",
                      step === i ? "bg-ink text-white" : "bg-line-2 text-ink-2",
                    )}
                  >
                    <s.icon size={18} />
                  </span>
                  <span className="min-w-0">
                    <span className="flex items-baseline gap-2">
                      <span className="text-[17px] font-semibold tracking-tight text-ink">{s.title}</span>
                      <span className="font-mono text-[12px] text-faint">{s.n}</span>
                    </span>
                    <span className={cn("mt-1.5 block text-[14.5px] leading-relaxed text-muted", step !== i && "line-clamp-2")}>{s.body}</span>
                    {step === i ? <span className="mt-3 block text-[13px] font-medium text-brand-700">{s.meta}</span> : null}
                  </span>
                </button>
              </li>
            ))}
          </ol>
          <div className="card p-5 sm:p-6">{step === 0 ? <Configure /> : step === 1 ? <Test /> : <Deploy />}</div>
        </Reveal>
      </div>
    </section>
  );
}
