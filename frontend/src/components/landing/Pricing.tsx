import { Check } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const STEPS = [
  {
    n: "1",
    title: "Book a 30-minute demo",
    body: "Tell us what your agent should do. We build a first version in the Studio with you and call it together.",
  },
  {
    n: "2",
    title: "Pilot on real calls",
    body: "Run it on a slice of your traffic. Every call is logged with its transcript, outcome, latency and cost, so you can judge it on data.",
  },
  {
    n: "3",
    title: "Get a plan sized to your usage",
    body: "Pricing depends on call minutes and the providers you choose. No per-seat licences and no long lock-in.",
  },
];

const INCLUDED = [
  "Every STT, LLM and TTS provider in the Studio",
  "Unlimited agents, versions and test calls",
  "Webhook tools and post-call webhooks",
  "Call logs with per-stage latency and cost",
  "Bring your own provider keys",
  "Help choosing models for your latency and budget",
];

export function Pricing() {
  return (
    <section id="pricing" className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="mx-auto max-w-[640px] text-center">
          <p className="eyebrow">Pricing</p>
          <h2 className="h-section mt-3">Priced for what you build.</h2>
          <p className="lead mt-5">
            A busy support line and a quiet reservations line cost very different amounts to run. We scope your agent with you
            on a demo and quote a plan that fits.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 lg:grid-cols-[1.4fr_1fr]">
          <Reveal className="rounded-2xl border border-line bg-white p-7 sm:p-10">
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

          <Reveal delay={0.06} className="flex flex-col rounded-2xl border border-ink bg-ink p-7 text-white sm:p-10">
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
