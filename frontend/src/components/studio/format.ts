/** Small display helpers shared by the Studio pages. */

/** Parse an API timestamp; naive ISO strings from the backend are UTC. */
export function parseTime(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const hasZone = /(Z|[+-]\d\d:?\d\d)$/.test(iso);
  const d = new Date(hasZone ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function timeAgo(iso: string | null | undefined): string {
  const d = parseTime(iso);
  if (!d) return "–";
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  if (s < 86400 * 7) return `${Math.round(s / 86400)}d ago`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function formatDateTime(iso: string | null | undefined): string {
  const d = parseTime(iso);
  if (!d) return "–";
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function formatMs(ms: number | null | undefined): string {
  return ms === null || ms === undefined || !Number.isFinite(ms) ? "–" : `${Math.round(ms)} ms`;
}

export function formatCost(usd: number | null | undefined): string {
  if (usd === null || usd === undefined || !Number.isFinite(usd)) return "–";
  if (usd === 0) return "$0";
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(2)}`;
}

export function formatSeconds(secs: number | null | undefined): string {
  if (secs === null || secs === undefined || !Number.isFinite(secs)) return "–";
  const s = Math.round(secs);
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

export function humanize(code: string): string {
  const s = code.replace(/[_-]+/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Outcome badge tones; unknown outcomes fall back to neutral. */
export const OUTCOME_TONE: Record<string, string> = {
  completed: "bg-brand-50 text-brand-800 border-brand-100",
  tool_used: "bg-sky-500/10 text-sky-500 border-sky-500/15",
  transferred: "bg-sky-500/10 text-sky-500 border-sky-500/15",
  abandoned: "bg-line-2 text-muted border-line",
  idle_timeout: "bg-amber-500/10 text-ink-2 border-amber-500/20",
  time_limit: "bg-amber-500/10 text-ink-2 border-amber-500/20",
  error: "bg-coral-500/10 text-coral-500 border-coral-500/20",
  in_progress: "bg-white text-brand-700 border-brand-200",
};
