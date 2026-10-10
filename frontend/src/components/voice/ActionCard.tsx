import {
  CircleAlert,
  CircleCheck,
  PhoneForwarded,
  PhoneOff,
  Webhook,
  type LucideIcon,
} from "lucide-react";
import { cn } from "@/lib/utils";

/** One thing the agent did during a call (tool call, hang-up, transfer…). */
export type AgentAction = {
  kind: string;
  title: string;
  detail?: string;
};

const STYLES: Record<string, { icon: LucideIcon; tone: string }> = {
  tool: { icon: Webhook, tone: "text-brand-700 bg-brand-100" },
  success: { icon: CircleCheck, tone: "text-brand-700 bg-brand-100" },
  error: { icon: CircleAlert, tone: "text-coral-500 bg-coral-500/10" },
  transfer: { icon: PhoneForwarded, tone: "text-sky-500 bg-sky-500/10" },
  end: { icon: PhoneOff, tone: "text-muted bg-line-2" },
};

export function ActionCard({ action, className }: { action: AgentAction; className?: string }) {
  const { icon: Icon, tone } = STYLES[action.kind] ?? STYLES.tool;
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
        <p
          className={cn(
            "truncate font-semibold leading-tight text-ink",
            action.kind === "tool" ? "font-mono text-[12.5px]" : "text-[13px]",
          )}
        >
          {action.title}
        </p>
        {action.detail ? <p className="mt-0.5 truncate text-[12px] leading-tight text-muted">{action.detail}</p> : null}
      </div>
    </div>
  );
}

/** Action card fields from a transcript `tool` line's data (call reports). */
export function actionFromData(data: Record<string, unknown> | null, fallbackTitle: string): AgentAction {
  const d = data ?? {};
  return {
    kind: typeof d.kind === "string" ? d.kind : "tool",
    title: typeof d.title === "string" ? d.title : fallbackTitle,
    detail: typeof d.detail === "string" ? d.detail : undefined,
  };
}
