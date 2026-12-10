import { cn } from "@/lib/utils";

/** The mark's geometry, shared with app/icon.svg and the social card. */
export const MARK_BACKGROUND = "#0a5946"; // brand-800
export const MARK_BARS: [number, number, number][] = [
  // x, top, bottom on a 32 × 32 square: a short-tall-tallest-short-tall-short waveform
  [8.5, 14.5, 17.5],
  [11.5, 11.5, 20.5],
  [14.5, 9, 23],
  [17.5, 13, 19],
  [20.5, 10.5, 21.5],
  [23.5, 14.5, 17.5],
];

export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={cn("h-8 w-8", className)} aria-hidden>
      <rect width="32" height="32" rx="8" fill={MARK_BACKGROUND} />
      <g stroke="#fff" strokeWidth="2.2" strokeLinecap="round">
        {MARK_BARS.map(([x, top, bottom]) => (
          <path key={x} d={`M${x} ${top}V${bottom}`} />
        ))}
      </g>
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <LogoMark />
      <span className="text-[19px] font-semibold tracking-[-0.03em] text-ink">Conversa</span>
    </span>
  );
}
