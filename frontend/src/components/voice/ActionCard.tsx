import {
  CalendarCheck,
  CalendarClock,
  CalendarX,
  PhoneForwarded,
  PhoneOff,
  Pill,
  RefreshCw,
  ShieldAlert,
  UserCheck,
  type LucideIcon,
} from "lucide-react";
import { cn } from "@/lib/utils";

export type AgentAction = {
  kind: string;
  title: string;
  detail?: string;
};

const STYLES: Record<string, { icon: LucideIcon; tone: string }> = {
  verify: { icon: UserCheck, tone: "text-sky-500 bg-sky-500/10" },
  search: { icon: CalendarClock, tone: "text-ink-2 bg-line-2" },
  booked: { icon: CalendarCheck, tone: "text-brand-700 bg-brand-100" },
  rescheduled: { icon: RefreshCw, tone: "text-brand-700 bg-brand-100" },
  cancelled: { icon: CalendarX, tone: "text-coral-500 bg-coral-500/10" },
  refill: { icon: Pill, tone: "text-amber-500 bg-amber-500/10" },
  transfer: { icon: PhoneForwarded, tone: "text-coral-500 bg-coral-500/10" },
  emergency: { icon: ShieldAlert, tone: "text-coral-500 bg-coral-500/10" },
  end: { icon: PhoneOff, tone: "text-muted bg-line-2" },
};

export function ActionCard({ action, className }: { action: AgentAction; className?: string }) {
  const { icon: Icon, tone } = STYLES[action.kind] ?? STYLES.search;
  return (
    <div
      className={cn(
        "flex items-center gap-3 rounded-xl border border-line bg-white px-3 py-2.5 shadow-card animate-fade-up",
        className,
      )}
    >
      <span className={cn("grid h-8 w-8 shrink-0 place-items-center rounded-lg", tone)}>
        <Icon size={16} strokeWidth={2.2} />
      </span>
      <div className="min-w-0">
        <p className="text-[13px] font-semibold leading-tight text-ink">{action.title}</p>
        {action.detail ? <p className="truncate text-[12px] leading-tight text-muted mt-0.5">{action.detail}</p> : null}
      </div>
    </div>
  );
}
