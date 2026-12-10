"use client";

import { ArrowRight } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useLatency } from "@/lib/publicData";

function CallSkeleton() {
  return <div className="h-[600px] w-full rounded-2xl border border-line bg-white" />;
}

// WebRTC + mic APIs only exist in the browser. LiveDemo talks to the public
// `demo` agent and brings its own suggestions.
const LiveDemo = dynamic(() => import("@/components/voice/LiveDemo"), { ssr: false, loading: CallSkeleton });

/** The stack every agent runs on (see backend/config/models.yaml). */
const STACK = [
  { stage: "STT", name: "Deepgram Nova-3" },
  { stage: "LLM", name: "GPT-4.1 mini" },
  { stage: "TTS", name: "Azure Neural TTS" },
];

function MeasuredLatency() {
  const { data } = useLatency();
  const median = data?.median_ms.user_to_bot;
  if (!median) {
    return (
      <p className="mt-3 text-[14px] leading-relaxed text-muted">
        Response time is measured from the end of your sentence to the agent&apos;s first word.
      </p>
    );
  }
  return (
    <p className="mt-3 text-[14px] leading-relaxed text-muted">
      Median time from the end of your sentence to the agent&apos;s first word, over the last {data.calls} call
      {data.calls === 1 ? "" : "s"} on this server:{" "}
      <span className="font-mono font-semibold text-ink">{(median / 1000).toFixed(2)} s</span>. Measured live, not quoted.
    </p>
  );
}

export function Hero() {
  return (
    <section className="border-b border-line-2">
      <div className="container-x grid grid-cols-1 items-center gap-12 pt-12 pb-16 lg:grid-cols-[1.1fr_0.9fr] lg:gap-16 lg:pt-20 lg:pb-24">
        <div className="min-w-0">
          <p className="eyebrow">Self-improving Hinglish voice agents</p>
          <h1 className="h-display mt-4">Voice agents that get better from their own calls.</h1>
          <p className="lead mt-5 max-w-[540px]">
            Agents for e-commerce calls that switch between Hindi and English the way callers do. Every call is
            recorded and timed turn by turn. Cut-offs, slow replies and misheard numbers are flagged on their own, and
            every fix is tested on past calls before it ships.
          </p>

          <div className="mt-8 flex flex-col gap-3 sm:flex-row">
            <Link href="/studio" className="btn-primary h-12 px-6 text-[16px]">
              Open Studio <ArrowRight size={17} />
            </Link>
            <a href="#try" className="btn-ghost h-12 px-6 text-[16px]">
              Try the demo
            </a>
          </div>

          <div className="mt-10 max-w-[540px] border-t border-line-2 pt-6">
            <p className="text-[13px] font-medium text-faint">One stack, picked for Hinglish phone calls</p>
            <div className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-2">
              {STACK.map((s, i) => (
                <span key={s.stage} className="inline-flex items-center gap-2">
                  <span className="chip">
                    <span className="font-mono text-[11px] text-faint">{s.stage}</span>
                    {s.name}
                  </span>
                  {i < STACK.length - 1 ? <ArrowRight size={14} className="text-faint" aria-hidden /> : null}
                </span>
              ))}
            </div>
            <MeasuredLatency />
          </div>
        </div>

        <div id="try" className="mx-auto w-full max-w-[420px]">
          <p className="mb-3 rounded-xl border border-line-2 bg-wash px-4 py-3 text-[13.5px] leading-relaxed text-ink-2">
            <span className="font-medium text-ink">Demo: you&apos;re Rahul.</span> You ordered running shoes (order
            ZV10482, ₹1,299 cash on delivery, arriving Thursday). Riya from Zivo calls to confirm it. Answer in Hindi,
            English or both.
          </p>
          <LiveDemo />
        </div>
      </div>
    </section>
  );
}
