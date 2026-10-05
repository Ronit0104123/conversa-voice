import { Reveal } from "@/components/ui/Reveal";

const STATS = [
  {
    value: "23–42%",
    label: "of inbound calls to medical practices go unanswered.",
    source: "Patient Prism, 2026 (MGMA benchmarks)",
    href: "https://www.patientprism.com/blog/missed-calls-medical-practice-revenue/",
  },
  {
    value: "74%",
    label: "of patients say they'd switch providers after a poor phone experience.",
    source: "Keona Health patient survey",
    href: "https://keonahealth.com/resources/missed-calls-healthcare-call-abandonment-roi/",
  },
  {
    value: "#1",
    label: "access priority for 2026 is no-shows (27%), with phone access close behind (22%).",
    source: "MGMA Stat poll, Dec 2025",
    href: "https://www.mgma.com/mgma-stat/patient-access-priorities-for-2026",
  },
  {
    value: "$150B",
    label: "estimated yearly cost of missed appointments to US healthcare.",
    source: "Industry estimate, widely cited",
    href: "https://curogram.com/blog/how-much-each-year-do-no-shows-cost-the-u.s.-healthcare-system",
  },
];

export function Problem() {
  return (
    <section className="border-y border-line-2 py-24 sm:py-28">
      <div className="container-x">
        <Reveal className="max-w-[760px]">
          <p className="eyebrow">The front-desk problem</p>
          <h2 className="h-section mt-3">
            Patients call. Phones ring out. <span className="serif-accent text-muted">Revenue walks to the clinic down the street.</span>
          </h2>
          <p className="lead mt-5 max-w-[620px]">
            Front-desk teams juggle check-ins, insurance and a ringing phone at the same time. The calls that slip
            through are the ones patients make to book care.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-px overflow-hidden rounded-2xl border border-line bg-line sm:grid-cols-2 lg:grid-cols-4">
          {STATS.map((s, i) => (
            <Reveal key={s.value} delay={i * 0.06} className="flex flex-col bg-white p-7">
              <p className="text-[44px] font-semibold leading-none tracking-[-0.04em] text-ink">{s.value}</p>
              <p className="mt-4 text-[15px] leading-relaxed text-ink-2">{s.label}</p>
              <a
                href={s.href}
                target="_blank"
                rel="noreferrer"
                className="mt-auto pt-6 text-[12px] text-faint underline-offset-2 hover:text-muted hover:underline"
              >
                Source: {s.source}
              </a>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
