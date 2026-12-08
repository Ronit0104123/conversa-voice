import type { ContactStatus } from "@/lib/types";
import { cn } from "@/lib/utils";
import { humanize } from "../format";

const SEGMENTS: { status: ContactStatus; className: string }[] = [
  { status: "completed", className: "bg-brand-500" },
  { status: "failed", className: "bg-coral-500" },
  { status: "cancelled", className: "bg-faint" },
  { status: "in_call", className: "bg-sky-500" },
  { status: "dialing", className: "bg-sky-500/50" },
];

/** One bar split by contact status; whatever is left over is still queued. */
export function ProgressBar({
  statuses,
  total,
  className,
}: {
  statuses: Partial<Record<ContactStatus, number>>;
  total: number;
  className?: string;
}) {
  const label = SEGMENTS.filter((s) => statuses[s.status])
    .map((s) => `${humanize(s.status)}: ${statuses[s.status]}`)
    .join(", ");
  return (
    <div
      role="img"
      aria-label={total ? label || "Nothing dialled yet" : "No contacts"}
      title={label || undefined}
      className={cn("flex h-1.5 w-full overflow-hidden rounded-full bg-line-2", className)}
    >
      {total
        ? SEGMENTS.map((s) => {
            const n = statuses[s.status] ?? 0;
            return n ? <span key={s.status} className={s.className} style={{ width: `${(n / total) * 100}%` }} /> : null;
          })
        : null}
    </div>
  );
}
