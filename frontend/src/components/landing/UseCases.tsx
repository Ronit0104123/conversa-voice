import { BellRing, CalendarCheck, ClipboardList, Headset, UserSearch, UtensilsCrossed, type LucideIcon } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const CASES: { icon: LucideIcon; title: string; body: string; template?: boolean }[] = [
  {
    icon: Headset,
    title: "Customer support",
    body: "Answer common questions from your FAQ, look up orders in your own system, and end the call cleanly when the caller is done.",
    template: true,
  },
  {
    icon: CalendarCheck,
    title: "Appointment booking",
    body: "Check real availability, offer a couple of options, and book the one the caller picks, with a confirmation number read back.",
    template: true,
  },
  {
    icon: UserSearch,
    title: "Lead qualification",
    body: "Ask the questions your sales team needs (company, need, budget, timeline) and send the answers to your CRM through a webhook.",
    template: true,
  },
  {
    icon: UtensilsCrossed,
    title: "Reservations",
    body: "Take table or room bookings with date, time, party size and name, around the clock.",
    template: true,
  },
  {
    icon: ClipboardList,
    title: "Surveys and feedback",
    body: "Run short post-purchase or post-visit surveys by voice and receive every answer in the post-call webhook.",
  },
  {
    icon: BellRing,
    title: "Reminders and follow-ups",
    body: "Let people confirm, change or cancel by calling back. Inbound calls work today; outbound dialing is on the roadmap.",
  },
];

export function UseCases() {
  return (
    <section id="use-cases" className="border-t border-line-2 bg-wash py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">Use cases</p>
          <h2 className="h-section mt-3">
            Start from a template. <span className="text-muted">Or from a blank page.</span>
          </h2>
          <p className="lead mt-5 max-w-[620px]">
            Templates come with a working prompt, sensible turn-taking and tools wired to sample endpoints, so you can
            call them in minutes and then point the tools at your own APIs.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {CASES.map((c, i) => (
            <Reveal key={c.title} delay={(i % 3) * 0.05} className="card p-7">
              <div className="flex items-center justify-between gap-3">
                <div className="grid h-10 w-10 place-items-center rounded-xl border border-line bg-white">
                  <c.icon size={18} className="text-brand-700" />
                </div>
                {c.template ? (
                  <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-[12px] font-medium text-brand-700">Template</span>
                ) : null}
              </div>
              <h3 className="mt-5 text-[17px] font-semibold tracking-tight text-ink">{c.title}</h3>
              <p className="mt-2 text-[15px] leading-relaxed text-muted">{c.body}</p>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
