import { Plug, SlidersHorizontal, Rocket } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const STEPS = [
  {
    icon: Plug,
    n: "01",
    title: "Connect your phone line & EHR",
    body: "Forward overflow or after-hours calls to Conversa, or port a number. We connect to your scheduling system through FHIR R4 or your PM system's API.",
    meta: "Twilio · SIP · FHIR R4",
  },
  {
    icon: SlidersHorizontal,
    n: "02",
    title: "Set your rules",
    body: "Visit types, provider preferences, insurance list, escalation paths, and which requests always go to a human. Your policies, enforced in code, not left to the model.",
    meta: "No-code configuration",
  },
  {
    icon: Rocket,
    n: "03",
    title: "Go live, then improve weekly",
    body: "Start with overflow, review every transcript in the dashboard, and expand coverage as resolution rates climb. Most practices go live in days, not months.",
    meta: "Days to launch",
  },
];

export function HowItWorks() {
  return (
    <section id="how" className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">How it works</p>
          <h2 className="h-section mt-3">
            Live in days. <span className="serif-accent text-muted">No rip-and-replace.</span>
          </h2>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <Reveal key={s.n} delay={i * 0.08} className="card relative p-7">
              <div className="flex items-center justify-between">
                <div className="grid h-11 w-11 place-items-center rounded-xl bg-ink text-white">
                  <s.icon size={19} />
                </div>
                <span className="font-mono text-[13px] text-faint">{s.n}</span>
              </div>
              <h3 className="mt-6 text-[19px] font-semibold tracking-tight text-ink">{s.title}</h3>
              <p className="mt-2.5 text-[15px] leading-relaxed text-muted">{s.body}</p>
              <p className="mt-6 text-[13px] font-medium text-brand-700">{s.meta}</p>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
