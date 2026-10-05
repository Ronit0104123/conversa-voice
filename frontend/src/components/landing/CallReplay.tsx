"use client";

import { useInView } from "framer-motion";
import { Pause, Play, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { ActionCard, type AgentAction } from "@/components/voice/ActionCard";
import { cn } from "@/lib/utils";

type Step = { who: "caller" | "ava"; text: string } | { who: "action"; action: AgentAction };

const SCENARIOS: { id: string; label: string; blurb: string; time: string; steps: Step[] }[] = [
  {
    id: "reschedule",
    label: "Reschedule + refill",
    blurb: "An established patient calls at 9:12 PM, after the front desk has gone home.",
    time: "9:12 PM",
    steps: [
      { who: "ava", text: "Thanks for calling Harbor Family Medicine, this is Ava, the virtual assistant. How can I help?" },
      { who: "caller", text: "Hi, I need to move my appointment on Thursday, and I'm almost out of metformin." },
      { who: "ava", text: "I can help with both. Can I get your full name and date of birth?" },
      { who: "caller", text: "Marcus Johnson, July fourteenth, nineteen sixty-two." },
      { who: "action", action: { kind: "verify", title: "Identity verified", detail: "Marcus J. · 1 upcoming visit" } },
      { who: "ava", text: "Thanks, Marcus. I see your follow-up with Doctor Okafor on Thursday at ten twenty. When would work better?" },
      { who: "caller", text: "Anything early next week, ideally first thing." },
      { who: "action", action: { kind: "search", title: "Found 2 openings", detail: "Mon 8:00 AM · Wed 8:20 AM" } },
      { who: "ava", text: "I have Monday at eight A M, or Wednesday at eight twenty, both with Doctor Okafor." },
      { who: "caller", text: "Monday at eight is perfect." },
      { who: "action", action: { kind: "rescheduled", title: "Appointment moved", detail: "Mon Oct 13 · 8:00 AM · Dr. Okafor" } },
      { who: "ava", text: "Done. You're now Monday at eight A M. For the metformin, which pharmacy should we send it to?" },
      { who: "caller", text: "Walgreens on University Avenue." },
      { who: "action", action: { kind: "refill", title: "Refill request sent", detail: "Metformin 500 mg → Walgreens" } },
      { who: "ava", text: "I've sent that to Doctor Okafor. Refills are reviewed within two business days, and the pharmacy will text you." },
    ],
  },
  {
    id: "new",
    label: "New patient",
    blurb: "A new patient calls during the lunch rush. Zero hold time, booked in under two minutes.",
    time: "12:34 PM",
    steps: [
      { who: "ava", text: "Thanks for calling Harbor Family Medicine, this is Ava. How can I help today?" },
      { who: "caller", text: "Hi, I just moved here and I'm looking for a new primary care doctor. Do you take Cigna?" },
      { who: "ava", text: "Welcome! Yes, we accept Cigna. I can get you set up. What's your full name and date of birth?" },
      { who: "caller", text: "Sam Rivera, May second, nineteen ninety-one." },
      { who: "action", action: { kind: "verify", title: "New patient registered", detail: "Sam R. · Cigna" } },
      { who: "ava", text: "Got it, Sam. New patient visits are forty minutes. Do mornings or afternoons work better?" },
      { who: "caller", text: "Afternoons, and sooner is better." },
      { who: "action", action: { kind: "search", title: "Found 2 openings", detail: "Thu 2:20 PM · Fri 1:40 PM" } },
      { who: "ava", text: "I have this Thursday at two twenty with Doctor Patel, or Friday at one forty with Doctor Okafor." },
      { who: "caller", text: "Thursday with Doctor Patel." },
      { who: "action", action: { kind: "booked", title: "Appointment booked", detail: "Thu Oct 9 · 2:20 PM · Dr. Patel" } },
      { who: "ava", text: "You're booked for Thursday at two twenty. I'm texting you intake forms now. Please arrive fifteen minutes early with your insurance card." },
    ],
  },
  {
    id: "urgent",
    label: "Urgent symptoms",
    blurb: "Ava never diagnoses. She recognises red flags instantly and escalates to a human.",
    time: "7:48 AM",
    steps: [
      { who: "ava", text: "Thanks for calling Harbor Family Medicine, this is Ava. How can I help?" },
      { who: "caller", text: "I want to book something. I've had a tight feeling in my chest since this morning and I'm a bit short of breath." },
      { who: "action", action: { kind: "emergency", title: "Red-flag symptoms detected", detail: "Chest tightness + shortness of breath" } },
      { who: "ava", text: "I'm sorry you're feeling this way. Chest tightness with shortness of breath can be serious. If it's severe or getting worse, please hang up and call nine one one now." },
      { who: "caller", text: "It's not terrible, but it's not going away." },
      { who: "ava", text: "I'm going to connect you with our nurse right now so they can advise you today. I'll pass along what you told me so you won't need to repeat it." },
      { who: "action", action: { kind: "transfer", title: "Warm transfer → nurse triage", detail: "URGENT · chest tightness since AM, mild SOB" } },
    ],
  },
];

function stepDuration(step: Step) {
  if (step.who === "action") return 900;
  return Math.min(5200, 900 + step.text.length * 38);
}

function Waveform({ active }: { active: boolean }) {
  return (
    <div className="flex h-5 items-center gap-[3px]" aria-hidden>
      {Array.from({ length: 14 }).map((_, i) => (
        <span
          key={i}
          className={cn("w-[3px] rounded-full bg-brand-500 transition-all duration-300", active ? "opacity-100" : "opacity-30")}
          style={{
            height: active ? `${30 + ((i * 37) % 70)}%` : "20%",
            animation: active ? `wave 520ms ease-in-out ${i * 55}ms infinite alternate` : "none",
          }}
        />
      ))}
    </div>
  );
}

export function CallReplay() {
  const [scenarioId, setScenarioId] = useState(SCENARIOS[0].id);
  const [shown, setShown] = useState(0);
  const [paused, setPaused] = useState(false);
  const [manual, setManual] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const inView = useInView(panel, { once: true, margin: "-120px" });
  const scenario = useMemo(() => SCENARIOS.find((s) => s.id === scenarioId)!, [scenarioId]);

  const done = shown >= scenario.steps.length;
  // Autoplay once the panel scrolls into view; pause / replay are manual.
  const playing = (inView || manual) && !paused && !done;

  useEffect(() => {
    if (!playing) return;
    const delay = shown === 0 ? 400 : stepDuration(scenario.steps[shown - 1]);
    const id = setTimeout(() => setShown((n) => n + 1), delay);
    return () => clearTimeout(id);
  }, [playing, shown, scenario]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [shown]);

  const select = (id: string) => {
    setScenarioId(id);
    setShown(0);
    setPaused(false);
    setManual(true);
  };

  const last = scenario.steps[shown - 1];
  const speaking = playing && last && last.who !== "action" ? last.who : null;
  return (
    <section id="replay" className="border-b border-line-2 py-24 sm:py-32">
      <div className="container-x grid grid-cols-1 gap-14 lg:grid-cols-[0.85fr_1.15fr] lg:items-center">
        <Reveal>
          <p className="eyebrow">Hear it handle real work</p>
          <h2 className="h-section mt-3">
            Calm, quick, and <span className="serif-accent text-brand-700">actually useful.</span>
          </h2>
          <p className="lead mt-5">
            Three typical calls, replayed step by step. Each card shows what Ava actually did in the scheduling system.
          </p>

          <div className="mt-8 flex flex-col gap-2">
            {SCENARIOS.map((s) => (
              <button
                key={s.id}
                onClick={() => select(s.id)}
                className={cn(
                  "rounded-2xl border px-5 py-4 text-left transition-all",
                  s.id === scenarioId ? "border-ink/15 bg-white shadow-card" : "border-transparent hover:bg-white/70",
                )}
              >
                <p className={cn("text-[15px] font-semibold", s.id === scenarioId ? "text-ink" : "text-ink-2")}>{s.label}</p>
                <p className="mt-0.5 text-[14px] leading-snug text-muted">{s.blurb}</p>
              </button>
            ))}
          </div>
        </Reveal>

        <Reveal delay={0.1}>
          <div ref={panel} className="overflow-hidden rounded-2xl border border-line bg-white">
            <div className="flex items-center justify-between border-b border-line-2 px-5 py-3.5">
              <div className="flex items-center gap-3">
                <span className="relative flex h-2.5 w-2.5">
                  {playing ? <span className="absolute inset-0 animate-ping rounded-full bg-coral-500/60" /> : null}
                  <span className={cn("relative h-2.5 w-2.5 rounded-full", playing ? "bg-coral-500" : "bg-faint")} />
                </span>
                <p className="text-[14px] font-semibold text-ink">Inbound call · {scenario.time}</p>
              </div>
              <div className="flex items-center gap-3">
                <Waveform active={!!speaking} />
                <button
                  onClick={() => (done ? select(scenarioId) : playing ? setPaused(true) : (setPaused(false), setManual(true)))}
                  className="grid h-8 w-8 place-items-center rounded-full border border-line text-ink hover:bg-wash"
                  aria-label={done ? "Replay" : playing ? "Pause" : "Play"}
                >
                  {done ? <RotateCcw size={14} /> : playing ? <Pause size={14} /> : <Play size={14} />}
                </button>
              </div>
            </div>

            <div ref={scroller} className="scrollbar-thin h-[460px] space-y-3 overflow-y-auto px-5 py-5">
              {scenario.steps.slice(0, shown).map((step, i) =>
                step.who === "action" ? (
                  <ActionCard key={`${scenarioId}-${i}`} action={step.action} className="mx-auto w-[88%]" />
                ) : (
                  <div key={`${scenarioId}-${i}`} className={cn("flex animate-fade-up", step.who === "caller" ? "justify-end" : "justify-start")}>
                    <div className="max-w-[84%]">
                      <p className={cn("mb-1 text-[11px] font-medium uppercase tracking-wider text-faint", step.who === "caller" && "text-right")}>
                        {step.who === "caller" ? "Caller" : "Ava"}
                      </p>
                      <div
                        className={cn(
                          "rounded-2xl px-4 py-2.5 text-[14.5px] leading-[1.5]",
                          step.who === "caller" ? "rounded-br-md bg-ink text-white" : "rounded-bl-md bg-line-2 text-ink",
                        )}
                      >
                        {step.text}
                      </div>
                    </div>
                  </div>
                ),
              )}
              {playing && !done && shown > 0 ? (
                <div className="flex gap-1 px-1 pt-1" aria-hidden>
                  {[0, 1, 2].map((d) => (
                    <span key={d} className="h-1.5 w-1.5 animate-bounce rounded-full bg-faint" style={{ animationDelay: `${d * 120}ms` }} />
                  ))}
                </div>
              ) : null}
            </div>

            <div className="h-1 bg-line-2">
              <div
                className="h-full bg-brand-500 transition-[width] duration-500"
                style={{ width: `${(shown / scenario.steps.length) * 100}%` }}
              />
            </div>
          </div>
        </Reveal>
      </div>
    </section>
  );
}
