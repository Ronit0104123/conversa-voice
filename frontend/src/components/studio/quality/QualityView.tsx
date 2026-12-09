"use client";

import { RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AgentSummary, FlagType, QualityAggregate, QualityReport } from "@/lib/types";
import { cn } from "@/lib/utils";
import { FLAG_LABEL } from "../flags";
import { formatMs, timeAgo } from "../format";
import { GuardedLink, useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, SelectInput, Skeleton } from "../ui";

// Columns of the per-version table, most telling first.
const COLUMNS: FlagType[] = ["cut_off", "late_end", "talked_over", "slow_reply", "missed_speech", "caller_correction", "agent_asked_again", "slow_tool"];

const pct = (rate: number | undefined) => (rate ? `${(rate * 100).toFixed(rate < 0.1 ? 1 : 0)}%` : "–");

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-line-2 bg-wash px-3 py-2">
      <p className="truncate text-[11.5px] text-faint">{label}</p>
      <p className="mt-0.5 truncate font-mono text-[15px] text-ink">{value}</p>
      {hint ? <p className="truncate text-[11px] text-faint">{hint}</p> : null}
    </div>
  );
}

function Overview({ q }: { q: QualityAggregate }) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
      <Tile label="Calls" value={String(q.calls)} hint={`${q.turns} caller turns`} />
      <Tile label="Cut off" value={pct(q.rates.cut_off)} hint="of caller turns" />
      <Tile label="Ended late" value={pct(q.rates.late_end)} hint="wait cap, caller was done" />
      <Tile label="Slow replies" value={pct(q.rates.slow_reply)} hint="over 2 s" />
      <Tile label="End-of-turn wait" value={formatMs(q.end_wait_ms.p50)} hint={`p90 ${formatMs(q.end_wait_ms.p90)}`} />
      <Tile label="Reply time" value={formatMs(q.reply_ms.p50)} hint={`p90 ${formatMs(q.reply_ms.p90)}`} />
    </div>
  );
}

function ByVersion({ versions }: { versions: Record<string, QualityAggregate> }) {
  const rows = Object.entries(versions).sort((a, b) => Number(b[0]) - Number(a[0]));
  const shown = COLUMNS.filter((c) => rows.some(([, q]) => q.flags[c]));
  return (
    <div className="scrollbar-thin overflow-x-auto">
      <table className="w-full min-w-[560px] text-left text-[13px]">
        <thead className="text-[11.5px] text-faint">
          <tr className="border-b border-line-2">
            <th className="py-2 pr-3 font-medium">Version</th>
            <th className="py-2 pr-3 font-medium">Calls</th>
            <th className="py-2 pr-3 font-medium">Turns</th>
            {shown.map((c) => (
              <th key={c} className="py-2 pr-3 font-medium">
                {FLAG_LABEL[c]}
              </th>
            ))}
            <th className="py-2 pr-3 font-medium">Wait p50</th>
            <th className="py-2 font-medium">Reply p50</th>
          </tr>
        </thead>
        <tbody className="font-mono text-[12.5px] text-ink-2">
          {rows.map(([v, q]) => (
            <tr key={v} className="border-b border-line-2 last:border-0">
              <td className="py-2 pr-3 text-ink">v{v}</td>
              <td className="py-2 pr-3">{q.calls}</td>
              <td className="py-2 pr-3">{q.turns}</td>
              {shown.map((c) => (
                <td key={c} className={cn("py-2 pr-3", q.rates[c] && "text-ink")} title={`${q.flags[c] ?? 0} of ${q.turns} turns`}>
                  {pct(q.rates[c])}
                </td>
              ))}
              <td className="py-2 pr-3">{formatMs(q.end_wait_ms.p50)}</td>
              <td className="py-2">{formatMs(q.reply_ms.p50)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Card({ title, aside, children }: { title: string; aside?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-line bg-white">
      <div className="flex items-center justify-between gap-2 border-b border-line-2 px-4 py-2.5">
        <h2 className="text-[13px] font-semibold text-ink">{title}</h2>
        {aside}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

export function QualityView({ initialAgentId }: { initialAgentId: string | null }) {
  const { handleError } = useStudio();
  const [agents, setAgents] = useState<AgentSummary[] | null>(null);
  const [agentId, setAgentId] = useState<string | null>(initialAgentId);
  const [report, setReport] = useState<QualityReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api<{ agents: AgentSummary[] }>("/api/agents")
      .then((r) => {
        setAgents(r.agents);
        setAgentId((id) => id ?? r.agents[0]?.id ?? null);
      })
      .catch((e) => setError(handleError(e)));
  }, [handleError]);

  const load = useCallback(async () => {
    if (!agentId) return;
    setLoading(true);
    try {
      setReport(await api<QualityReport>(`/api/agents/${encodeURIComponent(agentId)}/quality`));
      setError(null);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setLoading(false);
    }
  }, [agentId, handleError]);

  useEffect(() => {
    const id = setTimeout(load, 0);
    return () => clearTimeout(id);
  }, [load]);

  const pick = (id: string) => {
    setAgentId(id);
    setReport(null);
    window.history.replaceState(null, "", `/studio/quality?agent=${encodeURIComponent(id)}`);
  };

  const q = report?.overall;
  return (
    <main className="mx-auto max-w-[1200px] px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-ink">Quality</h1>
          <p className="mt-1 max-w-[640px] text-[14px] text-muted">
            How often each problem shows up per caller turn, from the automatic flags on every call. Compare versions to see
            whether a change helped.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="quality-agent" className="sr-only">
            Agent
          </label>
          <div className="w-[220px] max-w-[60vw]">
            <SelectInput id="quality-agent" value={agentId ?? ""} onChange={(e) => pick(e.target.value)} disabled={!agents?.length}>
              {(agents ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </SelectInput>
          </div>
          <button type="button" onClick={load} disabled={loading || !agentId} className={cn(buttonClass.secondary, "w-9 px-0")} aria-label="Refresh">
            <RefreshCw size={14} className={cn(loading && "animate-spin")} />
          </button>
        </div>
      </div>

      {error ? <ErrorNote className="mt-5">{error}</ErrorNote> : null}

      {!report ? (
        <div className="mt-5 space-y-4">
          <Skeleton className="h-20 rounded-xl" />
          <Skeleton className="h-48 rounded-xl" />
        </div>
      ) : !q?.calls ? (
        <p className="mt-8 rounded-xl border border-dashed border-line px-4 py-10 text-center text-[13.5px] text-muted">
          No calls with a turn log yet. Make a test call from the agent&apos;s editor and its numbers show up here.
        </p>
      ) : (
        <div className="mt-5 space-y-4">
          <Overview q={q} />
          <Card title="By version" aside={<span className="text-[11.5px] text-faint">flags per caller turn</span>}>
            <ByVersion versions={report.by_version} />
          </Card>
          <Card
            title="Recent flags"
            aside={
              <GuardedLink href="/studio/review" className="text-[12px] text-brand-700 hover:underline">
                Review them
              </GuardedLink>
            }
          >
            {report.recent_flags.length ? (
              <ul className="divide-y divide-line-2">
                {report.recent_flags.map((f, i) => (
                  <li key={i} className="flex items-center gap-2 py-2 text-[13px]">
                    <Badge tone={f.stage === "latency" ? "neutral" : "danger"}>{FLAG_LABEL[f.type] ?? f.type}</Badge>
                    <span className="min-w-0 flex-1 truncate text-muted" title={f.detail}>
                      {f.detail}
                    </span>
                    <span className="shrink-0 font-mono text-[11.5px] text-faint">
                      {f.agent_version ? `v${f.agent_version} · ` : ""}
                      {timeAgo(f.started_at)}
                    </span>
                    <GuardedLink
                      href={`/studio/calls?call=${encodeURIComponent(f.call_id)}${agentId ? `&agent=${encodeURIComponent(agentId)}` : ""}`}
                      className="shrink-0 text-[12px] text-brand-700 hover:underline"
                    >
                      Open
                    </GuardedLink>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-[13px] text-muted">No flags on recent calls.</p>
            )}
          </Card>
        </div>
      )}
    </main>
  );
}
