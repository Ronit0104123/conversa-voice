import type { CampaignStatus, ContactStatus } from "@/lib/types";

type Tone = "neutral" | "brand" | "warn" | "danger" | "info";

export const CAMPAIGN_TONE: Record<CampaignStatus, Tone> = {
  draft: "neutral",
  running: "brand",
  paused: "warn",
  completed: "info",
  cancelled: "neutral",
};

export const CONTACT_TONE: Record<ContactStatus, Tone> = {
  queued: "neutral",
  dialing: "brand",
  in_call: "brand",
  completed: "info",
  failed: "danger",
  cancelled: "neutral",
};

export const CONTACT_STATUSES: ContactStatus[] = ["queued", "dialing", "in_call", "completed", "failed", "cancelled"];

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** Contacts that are finished one way or another. */
export function doneCount(statuses: Partial<Record<ContactStatus, number>>): number {
  return (statuses.completed ?? 0) + (statuses.failed ?? 0) + (statuses.cancelled ?? 0);
}

/** "10:00:00" → "10:00", the form the time input uses. */
export const hhmm = (t: string) => t.slice(0, 5);

export function windowLabel(window: { days: number[]; start: string; end: string; timezone: string }): string {
  const days = window.days.length === 7 ? "Every day" : window.days.map((d) => DAYS[d]).join(", ");
  return `${days}, ${hhmm(window.start)}–${hhmm(window.end)} (${window.timezone})`;
}
