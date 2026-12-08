"use client";

import { Bot, Globe, Phone, Plus, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AgentSummary, Stats } from "@/lib/types";
import { cn } from "@/lib/utils";
import { formatCost, formatMs, formatSeconds, timeAgo } from "./format";
import { NewAgentDialog } from "./NewAgentDialog";
import { GuardedLink, useStudio } from "./StudioShell";
import { Badge, buttonClass, ErrorNote, Skeleton } from "./ui";

export function StatTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-white px-4 py-3.5">
      <p className="truncate text-[12.5px] text-muted">{label}</p>
      <p className="mt-1.5 truncate text-[22px] font-semibold leading-none tracking-[-0.02em] text-ink">{value}</p>
      {hint ? <p className="mt-1.5 truncate text-[12px] text-faint">{hint}</p> : null}
    </div>
  );
}

/** "ollama:gpt-oss:120b-cloud" → provider + detail chips. */
export function StackChips({ stack, className }: { stack: AgentSummary["stack"] | null | undefined; className?: string }) {
  if (!stack) return null;
  return (
    <div className={cn("flex flex-wrap gap-1", className)}>
      {(["stt", "llm", "tts"] as const).map((k) => {
        const [provider, ...rest] = String(stack[k] ?? "").split(":");
        if (!provider) return null;
        const detail = rest.join(":");
        return (
          <span
            key={k}
            title={`${k.toUpperCase()}: ${stack[k]}`}
            className="inline-flex max-w-full items-center gap-1 truncate rounded-md border border-line bg-wash px-1.5 py-0.5 font-mono text-[11px] text-ink-2"
          >
            <span className="text-faint">{k.toUpperCase()}</span>
            <span className="truncate">
              {provider}
              {detail ? <span className="text-muted">:{detail}</span> : null}
            </span>
          </span>
        );
      })}
    </div>
  );
}

function AgentRow({ agent }: { agent: AgentSummary }) {
  return (
    <li>
      <GuardedLink
        href={`/studio/agents/${encodeURIComponent(agent.id)}`}
        className="grid grid-cols-1 gap-x-6 gap-y-2 px-4 py-3.5 transition-colors hover:bg-wash sm:px-5 md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_64px_64px_88px] md:items-center"
      >
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <p className="truncate text-[14.5px] font-semibold text-ink">{agent.name}</p>
            {agent.is_public ? (
              <Badge tone="brand" title="Anyone can start a web call with this agent">
                <Globe size={11} /> Public
              </Badge>
            ) : null}
            {agent.phone_numbers.length ? (
              <Badge title={agent.phone_numbers.join(", ")}>
                <Phone size={11} /> {agent.phone_numbers.length}
              </Badge>
            ) : null}
            {agent.archived ? <Badge tone="warn">Archived</Badge> : null}
          </div>
          <p className="mt-0.5 truncate text-[13px] text-muted">{agent.description || "No description"}</p>
        </div>
        <StackChips stack={agent.stack} />
        <div className="flex items-center gap-4 text-[12.5px] text-muted md:contents">
          <span className="font-mono text-ink-2 md:text-right">v{agent.version}</span>
          <span className="md:text-right">
            <span className="font-mono text-ink-2">{agent.calls}</span>
            <span className="md:hidden"> calls</span>
          </span>
          <span className="md:text-right">{timeAgo(agent.updated_at)}</span>
        </div>
      </GuardedLink>
    </li>
  );
}

/** Studio home: account-wide stats and every agent. */
export function AgentsHome() {
  const { handleError, readOnly } = useStudio();
  const [agents, setAgents] = useState<AgentSummary[] | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    setRefreshing(true);
    try {
      const [a, s] = await Promise.all([api<{ agents: AgentSummary[] }>("/api/agents"), api<Stats>("/api/stats")]);
      setAgents(a.agents);
      setStats(s);
      setError(null);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setRefreshing(false);
    }
  }, [handleError]);

  useEffect(() => {
    const id = setTimeout(load, 0);
    return () => clearTimeout(id);
  }, [load]);

  const visible = (agents ?? []).filter((a) => !a.archived);

  return (
    <main className="mx-auto max-w-[1200px] px-4 py-8 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-ink">Agents</h1>
          <p className="mt-1 text-[14px] text-muted">Configure a voice agent, test it in the browser, then put it on a number.</p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={load} className={buttonClass.secondary} aria-label="Refresh" disabled={refreshing}>
            <RefreshCw size={14} className={cn(refreshing && "animate-spin")} />
          </button>
          <button
            type="button"
            onClick={() => setCreating(true)}
            className={buttonClass.primary}
            disabled={readOnly}
            title={readOnly ? "Sign in to create agents" : undefined}
          >
            <Plus size={15} /> New agent
          </button>
        </div>
      </div>

      <section aria-label="Overview" className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-5">
        {stats ? (
          <>
            <StatTile label="Agents" value={String(stats.agents ?? visible.length)} />
            <StatTile label="Calls" value={String(stats.total_calls)} hint={`${stats.calls_today} today`} />
            <StatTile label="Median response" value={formatMs(stats.median_latency_ms)} hint="End of speech → first audio" />
            <StatTile label="Avg call length" value={formatSeconds(stats.avg_duration_secs)} />
            <StatTile label="Estimated spend" value={formatCost(stats.total_cost_usd)} hint="Provider usage, all calls" />
          </>
        ) : (
          Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-[86px] rounded-xl" />)
        )}
      </section>

      {error ? <ErrorNote className="mt-6">{error}</ErrorNote> : null}

      <section aria-label="Agents" className="mt-6 overflow-hidden rounded-xl border border-line bg-white">
        <div className="hidden grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_64px_64px_88px] gap-x-6 border-b border-line-2 px-5 py-2.5 text-[12px] font-medium text-faint md:grid">
          <span>Agent</span>
          <span>Stack</span>
          <span className="text-right">Version</span>
          <span className="text-right">Calls</span>
          <span className="text-right">Updated</span>
        </div>
        {agents === null ? (
          <div className="space-y-3 p-5">
            {Array.from({ length: 3 }).map((_, i) => (
              <Skeleton key={i} className="h-12" />
            ))}
          </div>
        ) : visible.length === 0 ? (
          <div className="px-6 py-16 text-center">
            <span className="mx-auto grid h-10 w-10 place-items-center rounded-xl border border-line bg-wash text-muted">
              <Bot size={18} />
            </span>
            <p className="mt-4 text-[15px] font-semibold text-ink">No agents yet</p>
            <p className="mt-1 text-[14px] text-muted">Create one from a template to get started.</p>
            <button type="button" onClick={() => setCreating(true)} className={cn(buttonClass.primary, "mt-5")} disabled={readOnly}>
              <Plus size={15} /> New agent
            </button>
          </div>
        ) : (
          <ul className="divide-y divide-line-2">
            {visible.map((a) => (
              <AgentRow key={a.id} agent={a} />
            ))}
          </ul>
        )}
      </section>

      <NewAgentDialog open={creating} onClose={() => setCreating(false)} />
    </main>
  );
}
