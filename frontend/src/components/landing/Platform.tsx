import { Activity, FlaskConical, SlidersHorizontal, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { Reveal } from "@/components/ui/Reveal";

const STEPS: { icon: LucideIcon; title: string; body: string; href: string; cta: string }[] = [
  {
    icon: SlidersHorizontal,
    title: "Build in the Studio",
    body: "Prompt, first message, voice, webhook tools, turn-taking and post-call fields, all versioned. Or describe the agent and let the Copilot set it up.",
    href: "/studio",
    cta: "Open Studio",
  },
  {
    icon: FlaskConical,
    title: "Test before callers do",
    body: "Talk to the agent in the browser. Then run an eval suite from the command line: simulated callers with goals, real tool calls, and pass or fail checks on what the agent did.",
    href: "/studio",
    cta: "Test an agent",
  },
  {
    icon: Activity,
    title: "See every call",
    body: "Transcript, tool calls, extracted outcome and per-turn latency for each call, from the browser or from a phone campaign over Twilio.",
    href: "/studio/calls",
    cta: "Call logs",
  },
];

export function Platform() {
  return (
    <section id="platform" className="py-20 sm:py-28">
      <div className="container-x">
        <Reveal>
          <p className="eyebrow">How it works</p>
          <h2 className="h-section mt-3">Build, test, then watch it work.</h2>
        </Reveal>
        <div className="mt-10 grid grid-cols-1 gap-4 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <Reveal key={s.title} delay={0.05 * i} className="flex flex-col rounded-2xl border border-line bg-white p-6">
              <s.icon size={20} className="text-brand-600" aria-hidden />
              <h3 className="mt-4 text-[17px] font-semibold text-ink">{s.title}</h3>
              <p className="mt-2 flex-1 text-[14.5px] leading-relaxed text-muted">{s.body}</p>
              <Link href={s.href} className="mt-5 text-[14px] font-medium text-ink underline decoration-line underline-offset-4 hover:decoration-ink">
                {s.cta}
              </Link>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
