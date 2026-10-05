import { Check } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";
import { cn } from "@/lib/utils";

const TIERS = [
  {
    name: "Pilot",
    price: "Free",
    unit: "for 30 days",
    desc: "Prove it on your overflow and after-hours calls.",
    features: ["1 location, up to 500 minutes", "Scheduling, FAQs and transfers", "Call transcripts & dashboard", "Setup in under a week"],
    cta: "Start a pilot",
    featured: false,
  },
  {
    name: "Practice",
    price: "$0.15",
    unit: "per minute",
    desc: "For independent practices and multi-location groups.",
    features: [
      "Unlimited concurrent calls",
      "EHR / PM scheduling integration",
      "Refills, reminders & triage routing",
      "Custom voice, greeting and rules",
      "BAA included",
    ],
    cta: "Book a demo",
    featured: true,
  },
  {
    name: "Health system",
    price: "Custom",
    unit: "annual agreement",
    desc: "For hospitals and enterprise contact centers.",
    features: ["Dedicated deployment & data residency", "SSO, audit export, SIEM", "Custom workflows & outbound campaigns", "24/7 support with SLAs"],
    cta: "Talk to sales",
    featured: false,
  },
];

export function Pricing() {
  return (
    <section id="pricing" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="mx-auto max-w-[640px] text-center">
          <p className="eyebrow">Pricing</p>
          <h2 className="h-section mt-3">Pay for conversations, not seats.</h2>
          <p className="lead mt-5">No setup fees. No per-provider licences. Cancel any time.</p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 lg:grid-cols-3">
          {TIERS.map((t, i) => (
            <Reveal
              key={t.name}
              delay={i * 0.06}
              className={cn(
                "relative flex flex-col rounded-2xl border p-8",
                t.featured ? "border-ink bg-ink text-white" : "border-line bg-white",
              )}
            >
              {t.featured ? (
                <span className="absolute top-6 right-6 rounded-full bg-brand-400/15 px-2.5 py-1 text-[12px] font-semibold text-brand-300">
                  Most popular
                </span>
              ) : null}
              <p className={cn("text-[15px] font-semibold", t.featured ? "text-white" : "text-ink")}>{t.name}</p>
              <p className={cn("mt-1 text-[14px]", t.featured ? "text-white/60" : "text-muted")}>{t.desc}</p>
              <p className="mt-7 flex items-baseline gap-2">
                <span className="text-[44px] font-semibold leading-none tracking-[-0.04em]">{t.price}</span>
                <span className={cn("text-[14px]", t.featured ? "text-white/60" : "text-muted")}>{t.unit}</span>
              </p>
              <ul className="mt-8 flex-1 space-y-3">
                {t.features.map((f) => (
                  <li key={f} className="flex items-start gap-2.5 text-[15px]">
                    <Check size={17} className={cn("mt-0.5 shrink-0", t.featured ? "text-brand-300" : "text-brand-600")} />
                    <span className={t.featured ? "text-white/85" : "text-ink-2"}>{f}</span>
                  </li>
                ))}
              </ul>
              <a
                href="#demo"
                className={cn("mt-9 h-12", t.featured ? "btn bg-white px-5 text-[15px] text-ink hover:bg-white/90" : "btn-ghost")}
              >
                {t.cta}
              </a>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
