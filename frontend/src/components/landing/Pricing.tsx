import { Check } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const STEPS = [
  {
    n: "1",
    title: "Book a 30-minute demo",
    body: "We set Ava up with your clinic's name, doctors and timings, and you hear her answer your calls live.",
  },
  {
    n: "2",
    title: "Run a free pilot",
    body: "Start with after-hours and overflow calls. Every call is logged with a transcript and outcome, so you see exactly what she handles.",
  },
  {
    n: "3",
    title: "Get a plan sized to you",
    body: "Pricing is based on your call volume, languages and integrations. No per-seat licences, no long lock-in.",
  },
];

const INCLUDED = [
  "Setup and configuration done for you",
  "Booking, rescheduling, cancellations and FAQs",
  "Hindi, English and Hinglish",
  "Call transcripts and outcomes for your team",
  "Callback requests to your staff when needed",
  "Changes to timings, doctors and greeting anytime",
];

export function Pricing() {
  return (
    <section id="pricing" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="mx-auto max-w-[640px] text-center">
          <p className="eyebrow">Pricing</p>
          <h2 className="h-section mt-3">Priced for your clinic.</h2>
          <p className="lead mt-5">
            Every practice gets different calls. We scope Ava with you on a demo and quote a plan that fits your volume.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 lg:grid-cols-[1.4fr_1fr]">
          <Reveal className="rounded-2xl border border-line bg-white p-8 sm:p-10">
            <ol className="space-y-8">
              {STEPS.map((s) => (
                <li key={s.n} className="flex gap-5">
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-full border border-line font-mono text-[14px] font-semibold text-ink">
                    {s.n}
                  </span>
                  <div>
                    <p className="text-[16px] font-semibold text-ink">{s.title}</p>
                    <p className="mt-1.5 text-[15px] leading-relaxed text-muted">{s.body}</p>
                  </div>
                </li>
              ))}
            </ol>
          </Reveal>

          <Reveal delay={0.06} className="flex flex-col rounded-2xl border border-ink bg-ink p-8 text-white sm:p-10">
            <p className="text-[15px] font-semibold">Custom plan</p>
            <p className="mt-1 text-[14px] text-white/60">Quoted after your demo</p>
            <ul className="mt-8 flex-1 space-y-3">
              {INCLUDED.map((f) => (
                <li key={f} className="flex items-start gap-2.5 text-[15px]">
                  <Check size={17} className="mt-0.5 shrink-0 text-brand-300" />
                  <span className="text-white/85">{f}</span>
                </li>
              ))}
            </ul>
            <a href="#demo" className="btn mt-9 h-12 bg-white px-5 text-[15px] text-ink hover:bg-white/90">
              Book a demo
            </a>
          </Reveal>
        </div>
      </div>
    </section>
  );
}
