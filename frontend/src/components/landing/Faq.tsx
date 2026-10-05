import { ChevronDown } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const FAQS = [
  {
    q: "Is Conversa HIPAA compliant?",
    a: "Conversa is built for HIPAA: we sign a Business Associate Agreement, encrypt data in transit and at rest, keep an audit trail of every call and action, and only use model vendors that also sign BAAs. Patient data is never used to train models.",
  },
  {
    q: "Which EHR and practice-management systems do you work with?",
    a: "Ava talks to a scheduling layer that maps onto FHIR R4 Slot and Appointment resources, or your PM system's scheduling API. We confirm your exact system and integration path during the demo.",
  },
  {
    q: "Will patients know they're talking to an AI?",
    a: "Yes. Ava introduces herself as a virtual assistant on every call. Patients can ask for a person at any time and are transferred with a written summary.",
  },
  {
    q: "What happens in an emergency?",
    a: "When a caller describes red-flag symptoms, Ava immediately directs them to 911 (or 988 for a mental-health crisis) and offers an urgent transfer to your nurse line. She never diagnoses or gives medical advice.",
  },
  {
    q: "How natural does it sound? How fast is it?",
    a: "Ava uses streaming speech recognition with built-in end-of-turn detection, Claude for reasoning, and Cartesia's low-latency voice. Replies typically start in under a second, and callers can interrupt her naturally. Try the live demo at the top of this page.",
  },
  {
    q: "How long does it take to go live?",
    a: "Most practices start with overflow and after-hours calls within a week. You review transcripts in the dashboard and expand coverage as resolution rates climb.",
  },
];

export function Faq() {
  return (
    <section id="faq" className="border-t border-line-2 py-24 sm:py-32">
      <div className="container-x grid grid-cols-1 gap-12 lg:grid-cols-[0.8fr_1.2fr]">
        <Reveal>
          <p className="eyebrow">FAQ</p>
          <h2 className="h-section mt-3">Questions, answered.</h2>
          <p className="lead mt-5">
            Anything else? <a href="#demo" className="text-ink underline decoration-line underline-offset-4 hover:decoration-ink">Ask us directly</a>.
          </p>
        </Reveal>
        <Reveal delay={0.05} className="divide-y divide-line border-y border-line">
          {FAQS.map((f) => (
            <details key={f.q} className="group py-5 [&_summary::-webkit-details-marker]:hidden">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-6 text-[17px] font-medium text-ink">
                {f.q}
                <ChevronDown size={18} className="shrink-0 text-faint transition-transform duration-300 group-open:rotate-180" />
              </summary>
              <p className="mt-3 pr-10 text-[15px] leading-relaxed text-muted">{f.a}</p>
            </details>
          ))}
        </Reveal>
      </div>
    </section>
  );
}
