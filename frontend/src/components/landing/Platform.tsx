import { Activity, Flag, ShieldCheck, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { Reveal } from "@/components/ui/Reveal";

const STEPS: { icon: LucideIcon; title: string; body: string; href: string; cta: string }[] = [
  {
    icon: Activity,
    title: "Every turn measured",
    body: "Each call is recorded on two tracks with a timed log of every turn: when the caller paused, what the turn model decided, and when the agent answered.",
    href: "/studio/calls",
    cta: "Call logs",
  },
  {
    icon: Flag,
    title: "Mistakes flagged on their own",
    body: "Cut-offs, late or slow replies, talking over the caller and misheard numbers are flagged after every call. A quick listen turns each flag into a label.",
    href: "/studio/review",
    cta: "Review queue",
  },
  {
    icon: ShieldCheck,
    title: "Fixes proven before they ship",
    body: "Prompt fixes must pass the agent's test calls. Turn settings are replayed on recorded calls. A turn model retrained on your calls is benchmarked against the current one. Only a better version goes live.",
    href: "/studio/quality",
    cta: "Quality",
  },
];

export function Platform() {
  return (
    <section id="platform" className="py-20 sm:py-28">
      <div className="container-x">
        <Reveal>
          <p className="eyebrow">How it improves</p>
          <h2 className="h-section mt-3">Measure, catch, prove the fix.</h2>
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
