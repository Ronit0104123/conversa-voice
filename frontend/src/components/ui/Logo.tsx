import { cn } from "@/lib/utils";

export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={cn("h-8 w-8", className)} aria-hidden>
      <rect width="32" height="32" rx="9" className="fill-ink" />
      <g className="stroke-brand-300" strokeWidth="2.6" strokeLinecap="round">
        <path d="M9 13.5v5" />
        <path d="M13.3 10v12" />
        <path d="M17.6 12.5v7" />
        <path d="M21.9 14.5v3" />
      </g>
      <circle cx="24.6" cy="9.4" r="2.4" className="fill-brand-400" />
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
