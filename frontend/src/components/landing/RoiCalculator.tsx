"use client";

import { useMemo, useState } from "react";
import { Reveal } from "@/components/ui/Reveal";

const fmt = (n: number) => n.toLocaleString("en-US", { maximumFractionDigits: 0 });
const money = (n: number) => `$${fmt(n)}`;

function Slider({
  label,
  value,
  min,
  max,
  step,
  onChange,
  display,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (v: number) => void;
  display: string;
}) {
  const pct = ((value - min) / (max - min)) * 100;
  return (
    <label className="block">
      <div className="flex items-baseline justify-between">
        <span className="text-[14px] text-ink-2">{label}</span>
        <span className="font-mono text-[15px] font-semibold text-ink">{display}</span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="mt-3 h-1.5 w-full cursor-pointer appearance-none rounded-full accent-brand-600"
        style={{ background: `linear-gradient(to right, var(--color-brand-500) ${pct}%, var(--color-line) ${pct}%)` }}
      />
    </label>
  );
}

// Assumptions (shown to the user below the result).
const AVG_CALL_MIN = 2.5;
const PRICE_PER_MIN = 0.15;
const RESOLUTION_RATE = 0.6;
const STAFF_MIN_PER_CALL = 4;

export function RoiCalculator() {
  const [calls, setCalls] = useState(3000);
  const [missed, setMissed] = useState(25);
  const [bookingShare, setBookingShare] = useState(45);
  const [visitValue, setVisitValue] = useState(160);

  const r = useMemo(() => {
    const recoveredVisits = calls * (missed / 100) * (bookingShare / 100);
    const revenue = recoveredVisits * visitValue;
    const staffHours = (calls * RESOLUTION_RATE * STAFF_MIN_PER_CALL) / 60;
    const cost = calls * AVG_CALL_MIN * PRICE_PER_MIN;
    return { recoveredVisits, revenue, staffHours, cost, multiple: cost ? revenue / cost : 0 };
  }, [calls, missed, bookingShare, visitValue]);

  return (
    <section className="py-24 sm:py-32">
      <div className="container-x">
        <Reveal className="max-w-[720px]">
          <p className="eyebrow">ROI calculator</p>
          <h2 className="h-section mt-3">
            What missed calls <span className="serif-accent text-muted">really</span> cost you.
          </h2>
        </Reveal>

        <Reveal className="mt-12 grid grid-cols-1 overflow-hidden rounded-2xl border border-line lg:grid-cols-2">
          <div className="space-y-8 bg-white p-8 sm:p-10">
            <Slider label="Inbound calls per month" value={calls} min={300} max={30000} step={100} onChange={setCalls} display={fmt(calls)} />
            <Slider label="Calls that go unanswered today" value={missed} min={5} max={45} step={1} onChange={setMissed} display={`${missed}%`} />
            <Slider label="Missed callers who wanted an appointment" value={bookingShare} min={10} max={80} step={1} onChange={setBookingShare} display={`${bookingShare}%`} />
            <Slider label="Average revenue per visit" value={visitValue} min={60} max={600} step={5} onChange={setVisitValue} display={money(visitValue)} />
          </div>

          <div className="flex flex-col border-t border-line bg-ink p-8 text-white sm:p-10 lg:border-t-0 lg:border-l">
            <p className="text-[14px] text-white/60">Revenue recovered per month</p>
            <p className="mt-2 text-[56px] font-semibold leading-none tracking-[-0.04em]">{money(r.revenue)}</p>
            <p className="mt-3 text-[15px] text-white/70">
              from <b className="text-white">{fmt(r.recoveredVisits)}</b> visits that would otherwise have gone to voicemail.
            </p>

            <div className="mt-10 grid grid-cols-2 gap-6 border-t border-white/10 pt-8">
              <div>
                <p className="text-[13px] text-white/55">Staff hours freed</p>
                <p className="mt-1 text-[26px] font-semibold tracking-tight">{fmt(r.staffHours)} h</p>
              </div>
              <div>
                <p className="text-[13px] text-white/55">Return on Conversa</p>
                <p className="mt-1 text-[26px] font-semibold tracking-tight text-brand-300">{r.multiple.toFixed(1)}×</p>
              </div>
            </div>
            <p className="mt-auto pt-10 text-[12px] leading-relaxed text-white/45">
              Estimates only. Assumes {AVG_CALL_MIN}-minute average calls at ${PRICE_PER_MIN.toFixed(2)}/min, {RESOLUTION_RATE * 100}% of calls resolved
              without staff, and {STAFF_MIN_PER_CALL} staff minutes saved per resolved call.
            </p>
          </div>
        </Reveal>
      </div>
    </section>
  );
}
