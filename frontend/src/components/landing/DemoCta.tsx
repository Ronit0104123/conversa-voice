"use client";

import { ArrowRight, CircleCheck, LoaderCircle } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Reveal } from "@/components/ui/Reveal";
import { API_URL, cn } from "@/lib/utils";

// Free text on the backend (leads.call_volume); these are just quick picks.
const VOLUMES = ["Just exploring", "< 1k calls/mo", "1k – 10k", "10k+"];

export function DemoCta() {
  const [status, setStatus] = useState<"idle" | "sending" | "done" | "error">("idle");
  const [volume, setVolume] = useState(VOLUMES[0]);

  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setStatus("sending");
    try {
      const res = await fetch(`${API_URL}/api/leads`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          name: form.get("name"),
          email: form.get("email"),
          organization: form.get("organization") || null,
          role: form.get("role") || null,
          call_volume: volume,
        }),
      });
      setStatus(res.ok ? "done" : "error");
    } catch {
      setStatus("error");
    }
  };

  const input =
    "h-12 w-full rounded-xl border border-line bg-white px-4 text-[15px] text-ink outline-none transition-colors placeholder:text-faint focus:border-brand-400 focus:ring-4 focus:ring-brand-100";

  return (
    <section id="demo" className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="rounded-2xl border border-line bg-white">
          <div className="relative grid grid-cols-1 gap-12 p-8 sm:p-12 lg:grid-cols-2 lg:p-16">
            <div>
              <p className="eyebrow">Book a demo</p>
              <h2 className="h-section mt-3">
                Let&apos;s build <span className="text-brand-700">your</span> first agent together.
              </h2>
              <p className="lead mt-5">
                In 30 minutes we&apos;ll set up an agent for your use case in the Studio, pick a stack for your latency
                and budget, and call it live. No slides.
              </p>
              <ul className="mt-8 space-y-3 text-[15px] text-ink-2">
                {["A working agent for your use case", "A provider stack sized to your latency and budget", "A plan for connecting your APIs and phone numbers"].map(
                  (x) => (
                    <li key={x} className="flex items-center gap-2.5">
                      <CircleCheck size={18} className="text-brand-600" /> {x}
                    </li>
                  ),
                )}
              </ul>
            </div>

            {status === "done" ? (
              <div className="flex flex-col items-center justify-center rounded-2xl border border-brand-200 bg-brand-50 p-10 text-center">
                <CircleCheck size={40} className="text-brand-600" />
                <p className="mt-4 text-[20px] font-semibold text-ink">You&apos;re on the list.</p>
                <p className="mt-2 max-w-[320px] text-[15px] text-muted">We&apos;ll reach out within one business day to find a time.</p>
              </div>
            ) : (
              <form onSubmit={submit} className="space-y-3.5">
                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                  <input name="name" required placeholder="Full name" autoComplete="name" className={input} />
                  <input name="email" required type="email" placeholder="Work email" autoComplete="email" className={input} />
                </div>
                <input name="organization" placeholder="Company" autoComplete="organization" className={input} />
                <input name="role" placeholder="Your role (e.g. Founder, Engineer)" className={input} />
                <div>
                  <p className="mb-2 text-[13px] font-medium text-muted">Expected call volume</p>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    {VOLUMES.map((v) => (
                      <button
                        type="button"
                        key={v}
                        onClick={() => setVolume(v)}
                        className={cn(
                          "rounded-xl border px-2 py-2.5 text-[13px] font-medium transition-colors",
                          v === volume ? "border-ink bg-ink text-white" : "border-line bg-white text-ink-2 hover:border-ink/20",
                        )}
                      >
                        {v}
                      </button>
                    ))}
                  </div>
                </div>
                <button type="submit" disabled={status === "sending"} className="btn-primary h-12 w-full text-[16px]">
                  {status === "sending" ? <LoaderCircle size={18} className="animate-spin" /> : null}
                  Request a demo <ArrowRight size={17} />
                </button>
                {status === "error" ? (
                  <p className="text-center text-[13px] text-coral-500">Something went wrong. Please try again in a moment.</p>
                ) : (
                  <p className="text-center text-[12px] text-faint">We&apos;ll only use your details to arrange the demo.</p>
                )}
              </form>
            )}
          </div>
        </Reveal>
      </div>
    </section>
  );
}
