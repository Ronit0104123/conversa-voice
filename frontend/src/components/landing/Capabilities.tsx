import {
  CalendarCheck,
  CalendarClock,
  ClipboardList,
  Moon,
  PhoneForwarded,
  Pill,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";
import { ActionCard } from "@/components/voice/ActionCard";

function Feature({ icon: Icon, title, body }: { icon: LucideIcon; title: string; body: string }) {
  return (
    <div>
      <div className="grid h-10 w-10 place-items-center rounded-xl border border-line bg-white shadow-card">
        <Icon size={19} className="text-brand-700" />
      </div>
      <h3 className="mt-5 text-[18px] font-semibold tracking-tight text-ink">{title}</h3>
      <p className="mt-2 text-[15px] leading-relaxed text-muted">{body}</p>
    </div>
  );
}

function SlotPicker() {
  const slots = [
    { d: "Tue", t: "9:40", p: "Dr. Patel", on: true },
    { d: "Wed", t: "8:20", p: "Dr. Okafor", on: false },
    { d: "Thu", t: "11:00", p: "Dr. Patel", on: false },
  ];
  return (
    <div className="space-y-2">
      {slots.map((s) => (
        <div
          key={s.d}
          className={`grid grid-cols-[1fr_1fr_auto] items-center gap-2 rounded-xl border px-3.5 py-2.5 text-[13px] ${
            s.on ? "border-brand-300 bg-brand-50" : "border-line bg-white"
          }`}
        >
          <span className="font-semibold text-ink">
            {s.d} · {s.t} AM
          </span>
          <span className="text-muted">{s.p}</span>
          {s.on ? <CalendarCheck size={15} className="text-brand-600" /> : <span className="w-[15px]" />}
        </div>
      ))}
    </div>
  );
}

export function Capabilities() {
  return (
    <section id="product" className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="mx-auto max-w-[760px] text-center">
          <p className="eyebrow">What Ava handles</p>
          <h2 className="h-section mt-3">
            The calls that fill your queue, <span className="serif-accent text-brand-700">resolved end to end.</span>
          </h2>
          <p className="lead mx-auto mt-5 max-w-[600px]">
            Ava doesn&apos;t just take messages. She verifies the caller, reads real availability, makes the change and
            confirms it, then logs everything for your team.
          </p>
        </Reveal>

        <div className="mt-16 grid grid-cols-1 gap-5 lg:grid-cols-3">
          <Reveal className="card p-8 lg:col-span-2">
            <div className="grid grid-cols-1 gap-10 md:grid-cols-2">
              <Feature
                icon={CalendarClock}
                title="Scheduling, rescheduling & cancellations"
                body="Matches visit type, provider and preferred times against live availability, offers two or three real options, then books and texts a confirmation."
              />
              <div className="rounded-2xl border border-line-2 bg-wash p-4">
                <p className="mb-3 text-[12px] font-medium uppercase tracking-wider text-faint">Annual physical · next week, mornings</p>
                <SlotPicker />
                <ActionCard className="mt-3" action={{ kind: "booked", title: "Appointment booked", detail: "Tue Oct 14 · 9:40 AM · Dr. Anika Patel" }} />
              </div>
            </div>
          </Reveal>

          <Reveal delay={0.05} className="card p-8">
            <Feature
              icon={Pill}
              title="Prescription refills"
              body="Collects medication, dose and pharmacy, routes the request to the right provider, and never promises approval."
            />
            <ActionCard className="mt-6" action={{ kind: "refill", title: "Refill request sent", detail: "Metformin 500 mg → Walgreens, University Ave" }} />
          </Reveal>

          <Reveal className="card p-8">
            <Feature
              icon={PhoneForwarded}
              title="Smart triage & warm transfer"
              body="Recognises urgent symptoms and emergencies instantly, then hands off to the nurse line with a summary, so patients never repeat themselves."
            />
          </Reveal>

          <Reveal delay={0.05} className="card p-8">
            <Feature
              icon={ClipboardList}
              title="Insurance, hours & visit prep"
              body="Answers the questions that eat up staff time, using only your approved clinic facts. No guessing, no hallucinated policies."
            />
          </Reveal>

          <Reveal delay={0.1} className="card p-8">
            <Feature
              icon={Moon}
              title="After hours & overflow"
              body="Picks up nights, weekends and lunch rushes, and handles every call at once with zero hold time."
            />
          </Reveal>
        </div>

        <Reveal className="mt-5">
          <div className="flex flex-col items-start gap-4 rounded-2xl border border-line bg-white p-6 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-3">
              <ShieldCheck className="text-brand-600" size={22} />
              <p className="text-[15px] text-ink-2">
                <b className="font-semibold text-ink">Identity first.</b> Ava verifies name and date of birth before she
                reads or changes anything in a patient&apos;s chart.
              </p>
            </div>
            <a href="#safety" className="text-[14px] font-medium text-brand-700 hover:text-brand-800">
              How we keep patients safe →
            </a>
          </div>
        </Reveal>
      </div>
    </section>
  );
}
