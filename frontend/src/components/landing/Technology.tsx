import { AudioLines, Brain, Ear } from "lucide-react";
import { Reveal } from "@/components/ui/Reveal";

const STEPS = [
  {
    icon: Ear,
    title: "Listens",
    body: "Streaming speech recognition that knows when the caller has finished, not just when they've paused.",
  },
  {
    icon: Brain,
    title: "Understands and acts",
    body: "Works out what the caller needs and does it in your scheduling system: look up, book, move or cancel.",
  },
  {
    icon: AudioLines,
    title: "Replies naturally",
    body: "A warm, clear voice that starts speaking within about a second, and stops when the caller interrupts.",
  },
];

export function Technology() {
  return (
    <section className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[640px]">
          <p className="eyebrow">How Ava works on a call</p>
          <h2 className="h-section mt-3">Fast enough to feel like a conversation.</h2>
          <p className="lead mt-5">
            People notice long pauses on the phone. Every step streams, so Ava answers in about a second and callers
            can talk over her just like they would with a person.
          </p>
        </Reveal>

        <div className="mt-12 grid grid-cols-1 gap-5 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <Reveal key={s.title} delay={i * 0.05} className="card p-7">
              <s.icon size={20} className="text-brand-600" />
              <h3 className="mt-4 text-[17px] font-semibold tracking-tight text-ink">{s.title}</h3>
              <p className="mt-2 text-[15px] leading-relaxed text-muted">{s.body}</p>
            </Reveal>
          ))}
        </div>
      </div>
    </section>
  );
}
