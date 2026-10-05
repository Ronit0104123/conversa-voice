"use client";

import { ArrowRight, Check } from "lucide-react";
import dynamic from "next/dynamic";

function CallSkeleton() {
  return <div className="h-[600px] w-full rounded-2xl border border-line bg-white" />;
}

// WebRTC + mic APIs only exist in the browser.
const LiveDemo = dynamic(() => import("@/components/voice/LiveDemo"), { ssr: false, loading: CallSkeleton });

const POINTS = ["Answers every call, 24/7", "Books straight into your calendar", "Hands off to staff when needed"];

export function Hero() {
  return (
    <section className="border-b border-line-2">
      <div className="container-x grid grid-cols-1 items-center gap-12 pt-12 pb-16 lg:grid-cols-[1.1fr_0.9fr] lg:gap-16 lg:pt-20 lg:pb-24">
        <div className="min-w-0">
          <p className="eyebrow">AI receptionist for clinics</p>
          <h1 className="h-display mt-4">Every patient call, answered on the first ring.</h1>
          <p className="lead mt-5 max-w-[520px]">
            Ava picks up when your front desk can&apos;t. She books, reschedules and cancels appointments, answers common
            questions, and passes anything clinical to your team.
          </p>

          <div className="mt-8 flex flex-col gap-3 sm:flex-row">
            <a href="#demo" className="btn-primary h-12 px-6 text-[16px]">
              Book a demo <ArrowRight size={17} />
            </a>
            <a href="#replay" className="btn-ghost h-12 px-6 text-[16px]">
              Hear a sample call
            </a>
          </div>

          <ul className="mt-10 space-y-2.5">
            {POINTS.map((p) => (
              <li key={p} className="flex items-center gap-2.5 text-[15px] text-ink-2">
                <Check size={17} className="shrink-0 text-brand-600" /> {p}
              </li>
            ))}
          </ul>
        </div>

        <div id="try" className="mx-auto w-full max-w-[420px]">
          <LiveDemo />
        </div>
      </div>
    </section>
  );
}
