import { EyeOff, FileText, HeartPulse, Lock, PhoneForwarded, UserCheck } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const ITEMS = [
  {
    icon: HeartPulse,
    title: "Emergency-aware",
    body: "Red-flag symptoms trigger 911 or 988 guidance immediately, followed by an urgent hand-off to your nurse line.",
  },
  {
    icon: UserCheck,
    title: "Verify before access",
    body: "Name and date of birth are checked by the system, not the model, before any chart data is read or changed.",
  },
  {
    icon: EyeOff,
    title: "Minimum necessary",
    body: "Tools return only what the call needs. PHI never reaches the browser, and analytics show initials only.",
  },
  {
    icon: FileText,
    title: "Never gives medical advice",
    body: "No diagnoses, no dosing, no interpretation. Clinical questions go to clinicians, every time.",
  },
  {
    icon: PhoneForwarded,
    title: "Human in one step",
    body: "Callers can ask for a person at any point, and get one with a written summary, not a phone tree.",
  },
  {
    icon: Lock,
    title: "Built for HIPAA",
    body: "Encrypted in transit and at rest, full audit trail of every call and action, and region-specific compliance (DPDP in India, BAAs in the US).",
  },
];

export function Safety() {
  return (
    <section id="safety" className="border-y border-line-2 py-24 sm:py-32">
      <div className="container-x relative">
        <Reveal className="mx-auto max-w-[720px] text-center">
          <p className="eyebrow">Safety by design</p>
          <h2 className="h-section mt-3">
            Guardrails in the code, <span className="serif-accent text-brand-700">not just the prompt.</span>
          </h2>
          <p className="lead mx-auto mt-5 max-w-[600px]">
            A model can be talked into things. A scheduling API that refuses to book an unverified caller can&apos;t.
            Every rule that protects patients is enforced by the system around Ava.
          </p>
        </Reveal>

        <div className="mt-14 grid grid-cols-1 gap-px overflow-hidden rounded-2xl border border-line bg-line sm:grid-cols-2 lg:grid-cols-3">
          {ITEMS.map((item, i) => (
            <Reveal key={item.title} delay={(i % 3) * 0.05} className="bg-white p-7">
              <item.icon size={20} className="text-brand-600" />
              <h3 className="mt-4 text-[17px] font-semibold tracking-tight text-ink">{item.title}</h3>
              <p className="mt-2 text-[15px] leading-relaxed text-muted">{item.body}</p>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
