import { PhoneCall, Rocket, SlidersHorizontal } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const STEPS = [
  {
    icon: SlidersHorizontal,
    n: "01",
    title: "Configure",
    body: "Start from a template or a blank agent. Choose the models, write the prompt and first message, set turn-taking and call rules, and add your webhook tools.",
    meta: "Templates: support · booking · lead qualification · reservations",
  },
  {
    icon: PhoneCall,
    n: "02",
    title: "Test",
    body: "Call the agent from the editor. You hear the real pipeline and see the transcript, each tool call and the latency of every turn as it happens.",
    meta: "Browser test calls over WebRTC",
  },
  {
    icon: Rocket,
    n: "03",
    title: "Deploy",
    body: "Attach a phone number, point the post-call webhook at your system, and review calls in the log. Every change is saved as a new version.",
    meta: "Phone numbers · post-call webhooks · call logs",
  },
];

export function HowItWorks() {
  return (
    <section id="how" className="border-t border-line-2 bg-wash py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">How it works</p>
          <h2 className="h-section mt-3">
            Configure, test, deploy. <span className="text-muted">Then tune from real calls.</span>
          </h2>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <Reveal key={s.n} delay={i * 0.08} className="card relative flex flex-col p-7">
              <div className="flex items-center justify-between">
                <div className="grid h-11 w-11 place-items-center rounded-xl bg-ink text-white">
                  <s.icon size={19} />
                </div>
                <span className="font-mono text-[13px] text-faint">{s.n}</span>
              </div>
              <h3 className="mt-6 text-[19px] font-semibold tracking-tight text-ink">{s.title}</h3>
              <p className="mt-2.5 flex-1 text-[15px] leading-relaxed text-muted">{s.body}</p>
              <p className="mt-6 text-[13px] font-medium text-brand-700">{s.meta}</p>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
