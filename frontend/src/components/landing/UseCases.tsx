"use client";

import {
  CalendarCheck,
  ChevronRight,
  ClipboardList,
  Headset,
  UserSearch,
  UtensilsCrossed,
  Webhook,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { useTemplates } from "@/lib/publicData";
import type { Template } from "@/lib/types";
import { cn } from "@/lib/utils";

const CASES: { icon: LucideIcon; title: string; body: string; template?: string }[] = [
  {
    icon: Headset,
    title: "Customer support",
    body: "Answer common questions from a knowledge block and end the call cleanly when the caller is done. Add a webhook tool to look up orders in your own system.",
    template: "customer_support",
  },
  {
    icon: CalendarCheck,
    title: "Appointment booking",
    body: "Check availability through a webhook tool, offer a couple of options, and book the one the caller picks, with a confirmation code read back.",
    template: "appointment_booking",
  },
  {
    icon: UserSearch,
    title: "Lead qualification",
    body: "Ask the questions your sales team needs (company, need, budget, timeline) and send the answers to your CRM through a webhook.",
    template: "lead_qualification",
  },
  {
    icon: UtensilsCrossed,
    title: "Reservations",
    body: "Take table bookings with date, time, party size and name through a webhook tool.",
    template: "restaurant_reservations",
  },
  {
    icon: ClipboardList,
    title: "Surveys and feedback",
    body: "Run short post-purchase or post-visit surveys by voice and receive every answer in the post-call webhook.",
  },
];

function TemplatePreview({ t }: { t: Template }) {
  const tools = t.config.tools.filter((x) => x.enabled);
  const tt = t.config.turn_taking;
  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[1.3fr_0.7fr]">
      <div className="min-w-0">
        <p className="text-[12px] font-medium text-faint">First message</p>
        <p className="mt-1.5 rounded-lg bg-wash px-3.5 py-2.5 text-[14.5px] text-ink">“{t.config.first_message}”</p>
        <p className="mt-4 text-[12px] font-medium text-faint">System prompt</p>
        <pre className="scrollbar-thin mt-1.5 max-h-[260px] overflow-auto whitespace-pre-wrap rounded-lg border border-line-2 bg-wash p-3.5 font-mono text-[12.5px] leading-[1.65] text-ink-2">
          {t.config.system_prompt}
        </pre>
      </div>
      <div className="space-y-4">
        <div>
          <p className="text-[12px] font-medium text-faint">Tools</p>
          <ul className="mt-1.5 space-y-1.5">
            {tools.length ? (
              tools.map((x) => (
                <li key={x.name} className="rounded-lg border border-line px-3 py-2">
                  <span className="inline-flex items-center gap-1.5 font-mono text-[12.5px] font-medium text-ink">
                    <Webhook size={12} className="text-amber-500" /> {x.name}(
                    {Object.keys(x.parameters.properties ?? {}).join(", ")})
                  </span>
                  <span className="mt-0.5 block text-[12.5px] leading-snug text-muted">{x.description}</span>
                </li>
              ))
            ) : (
              <li className="text-[13px] text-muted">None — answers from its prompt and knowledge.</li>
            )}
            {t.config.call.end_call_enabled ? (
              <li className="font-mono text-[12.5px] text-faint">end_call(farewell) · built in</li>
            ) : null}
          </ul>
        </div>
        <div>
          <p className="text-[12px] font-medium text-faint">Stack & turn-taking</p>
          <div className="mt-1.5 flex flex-wrap gap-1.5 font-mono text-[11.5px]">
            {[
              `stt: ${t.config.stt.provider}`,
              `llm: ${t.config.llm.provider}`,
              `tts: ${t.config.tts.provider}${t.config.tts.voice ? `/${t.config.tts.voice}` : ""}`,
              `end_of_turn: ${tt.end_of_turn}`,
              `barge-in: ${tt.interruptions_enabled ? `on, ≥${Math.max(1, tt.interruption_min_words)} word` : "off"}`,
            ].map((x) => (
              <span key={x} className="rounded-md border border-line-2 bg-wash px-2 py-0.5 text-ink-2">
                {x}
              </span>
            ))}
          </div>
        </div>
        <Link href="/studio" className="btn-primary h-10 !px-4 !text-[14px]">
          Open it in the Studio <ChevronRight size={15} />
        </Link>
      </div>
    </div>
  );
}

export function UseCases() {
  const { data } = useTemplates();
  const [open, setOpen] = useState<string>("appointment_booking");
  const selected = data?.templates.find((t) => t.id === open);

  return (
    <section id="use-cases" className="border-t border-line-2 bg-wash py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">Use cases</p>
          <h2 className="h-section mt-3">
            Start from a template. <span className="text-muted">Or from a blank page.</span>
          </h2>
          <p className="lead mt-5 max-w-[620px]">
            Templates come with a working prompt, sensible turn-taking and tools wired to sample endpoints. Pick one to
            see exactly what&apos;s inside.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {CASES.map((c, i) => {
            const active = c.template === open;
            const Tag = c.template ? "button" : "div";
            return (
              <Reveal key={c.title} delay={(i % 3) * 0.05}>
                <Tag
                  {...(c.template ? { type: "button" as const, onClick: () => setOpen(c.template!), "aria-pressed": active } : {})}
                  className={cn(
                    "card flex h-full w-full flex-col p-6 text-left transition-colors",
                    c.template && "hover:border-ink/30",
                    active && "!border-ink",
                  )}
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="grid h-10 w-10 place-items-center rounded-xl border border-line bg-white">
                      <c.icon size={18} className="text-brand-700" />
                    </div>
                    {c.template ? (
                      <span className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2.5 py-0.5 text-[12px] font-medium text-brand-700">
                        Template <ChevronRight size={12} className={cn("transition-transform", active && "rotate-90")} />
                      </span>
                    ) : (
                      <span className="text-[12px] text-faint">From blank</span>
                    )}
                  </div>
                  <h3 className="mt-5 text-[17px] font-semibold tracking-tight text-ink">{c.title}</h3>
                  <p className="mt-2 text-[15px] leading-relaxed text-muted">{c.body}</p>
                </Tag>
              </Reveal>
            );
          })}
        </div>

        {selected ? (
          <div className="card mt-5 p-5 sm:p-7">
            <div className="mb-5 flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="text-[17px] font-semibold tracking-tight text-ink">Inside “{selected.name}”</h3>
              <p className="text-[13px] text-muted">{selected.description}</p>
            </div>
            <TemplatePreview t={selected} />
          </div>
        ) : null}
      </div>
    </section>
  );
}
