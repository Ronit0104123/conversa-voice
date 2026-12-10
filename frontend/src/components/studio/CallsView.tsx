"use client";

import { ArrowLeft, Bot, Globe, PhoneIncoming, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ActionCard, actionFromData } from "@/components/voice/ActionCard";
import { normalizeStack, SERVICE_LABEL, stackServices } from "@/components/voice/stack";
import { api } from "@/lib/api";
import type { AgentSummary, CallDetail, CallSummary, TranscriptLine } from "@/lib/types";
import { cn } from "@/lib/utils";
import { AuthedAudio } from "./audio";
import { TurnTimeline } from "./calls/TurnTimeline";
import { formatCost, formatDateTime, formatMs, formatSeconds, humanize, parseTime, timeAgo } from "./format";
import { GuardedLink, useStudio } from "./StudioShell";
import { Badge, buttonClass, ErrorNote, OutcomeBadge, SelectInput, Skeleton } from "./ui";

const POLL_MS = 5000;

const isLive = (c: CallSummary) => !c.ended_at;

function setQuery(agent: string | null, call: string | null) {
  const params = new URLSearchParams();
  if (agent) params.set("agent", agent);
  if (call) params.set("call", call);
  const qs = params.toString();
  window.history.replaceState(null, "", qs ? `/studio/calls?${qs}` : "/studio/calls");
}

/** "Phone call", "Web call" or "Voice test" (a simulated caller, from Tests). */
function channelLabel(channel: string): string {
  return channel === "phone" ? "Phone call" : channel === "test" ? "Voice test" : "Web call";
}

// ── List ──────────────────────────────────────────────────────────────────────
function CallRow({ call, selected, onSelect, showAgent }: { call: CallSummary; selected: boolean; onSelect: () => void; showAgent: boolean }) {
  const phone = call.channel === "phone";
  return (
    <li>
      <button
        type="button"
        onClick={onSelect}
        aria-current={selected ? "true" : undefined}
        className={cn(
          "flex w-full items-center gap-3 px-4 py-3 text-left transition-colors",
          selected ? "bg-brand-50/60" : "hover:bg-wash",
        )}
      >
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-line-2 text-ink-2" aria-hidden>
          {phone ? <PhoneIncoming size={14} /> : call.channel === "test" ? <Bot size={14} /> : <Globe size={14} />}
        </span>
        <span className="min-w-0 flex-1 leading-tight">
          <span className="flex items-center gap-2">
            <span className="truncate text-[13.5px] font-medium text-ink">
              {showAgent ? (call.agent_name ?? call.agent_id ?? "Unknown agent") : phone ? (call.caller_number ?? "Phone call") : channelLabel(call.channel)}
            </span>
            {call.agent_version ? <span className="shrink-0 font-mono text-[11px] text-faint">v{call.agent_version}</span> : null}
          </span>
          <span className="mt-0.5 block truncate text-[12px] text-faint">
            {timeAgo(call.started_at)} · {call.turn_count} turns
            {call.duration_secs ? ` · ${formatSeconds(call.duration_secs)}` : ""}
            {call.flag_count ? <span className="text-amber-600"> · {call.flag_count} flagged</span> : null}
          </span>
        </span>
        <span className="flex shrink-0 flex-col items-end gap-1">
          {call.analysis_outcome ? <Badge tone="info">{humanize(call.analysis_outcome)}</Badge> : <OutcomeBadge outcome={call.outcome} live={isLive(call)} />}
          <span className="font-mono text-[11.5px] text-muted">{formatMs(call.latency_p50_ms)}</span>
        </span>
      </button>
    </li>
  );
}

// ── Detail ────────────────────────────────────────────────────────────────────
function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-line-2 bg-wash px-3 py-2">
      <p className="truncate text-[11.5px] text-faint">{label}</p>
      <p className="mt-0.5 truncate font-mono text-[14px] text-ink" title={hint}>
        {value}
      </p>
    </div>
  );
}

const STAGE_ORDER = ["user_to_bot", "stt_ttfb", "llm_ttfb", "tts_ttfb"];
const STAGE_LABEL: Record<string, string> = {
  user_to_bot: "Response (end of speech → audio)",
  stt_ttfb: "STT time to first byte",
  llm_ttfb: "LLM time to first token",
  tts_ttfb: "TTS time to first audio",
};

/** Horizontal bars, one hue; values as text so nothing relies on colour alone. */
function StageLatency({ latency }: { latency: Record<string, number | null> }) {
  const entries = Object.entries(latency)
    .filter((e): e is [string, number] => typeof e[1] === "number" && Number.isFinite(e[1]))
    .sort(([a], [b]) => (STAGE_ORDER.indexOf(a) + 1 || 99) - (STAGE_ORDER.indexOf(b) + 1 || 99));
  if (!entries.length) return <p className="text-[13px] text-faint">No latency recorded.</p>;
  const max = Math.max(...entries.map(([, v]) => v));
  return (
    <ul className="space-y-2">
      {entries.map(([k, v]) => (
        <li key={k} className="grid grid-cols-[minmax(0,1fr)_64px] items-center gap-3">
          <div className="min-w-0">
            <p className="truncate text-[12.5px] text-ink-2">{STAGE_LABEL[k] ?? humanize(k)}</p>
            <div className="mt-1 h-1.5 rounded-full bg-line-2">
              <div
                className={cn("h-full rounded-full", k === "user_to_bot" ? "bg-ink" : "bg-brand-500")}
                style={{ width: `${Math.max(2, (v / max) * 100)}%` }}
              />
            </div>
          </div>
          <span className="text-right font-mono text-[12.5px] text-ink">{Math.round(v)} ms</span>
        </li>
      ))}
    </ul>
  );
}

/** One bar per agent reply; hover shows the exact value. */
function TurnLatencies({ values }: { values: number[] }) {
  if (!values.length) return <p className="text-[13px] text-faint">No turns measured.</p>;
  const max = Math.max(...values);
  const avg = values.reduce((a, b) => a + b, 0) / values.length;
  return (
    <div>
      <div className="flex h-20 items-end gap-[2px]" role="img" aria-label={`Response time per turn: ${values.map((v) => Math.round(v)).join(", ")} ms`}>
        {values.map((v, i) => (
          <div key={i} className="group relative flex h-full min-w-[4px] flex-1 items-end">
            <div className="w-full rounded-t-[3px] bg-brand-500 group-hover:bg-brand-700" style={{ height: `${Math.max(3, (v / max) * 100)}%` }} />
            <span className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-1 hidden -translate-x-1/2 rounded-md bg-ink px-1.5 py-0.5 font-mono text-[11px] whitespace-nowrap text-white group-hover:block">
              Turn {i + 1}: {Math.round(v)} ms
            </span>
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex justify-between border-t border-line-2 pt-1 text-[11.5px] text-faint">
        <span>Turn 1</span>
        <span className="font-mono">avg {Math.round(avg)} ms · max {Math.round(max)} ms</span>
        <span>Turn {values.length}</span>
      </div>
    </div>
  );
}

const USAGE_LABEL: Record<string, [string, (v: number) => string]> = {
  stt_seconds: ["Audio transcribed", (v) => formatSeconds(v)],
  llm_prompt_tokens: ["LLM input tokens", (v) => Math.round(v).toLocaleString()],
  llm_completion_tokens: ["LLM output tokens", (v) => Math.round(v).toLocaleString()],
  llm_cached_tokens: ["LLM cached tokens", (v) => Math.round(v).toLocaleString()],
  tts_characters: ["Characters spoken", (v) => Math.round(v).toLocaleString()],
};

function Usage({ usage, cost }: { usage: Record<string, number>; cost: number | null }) {
  const rows = Object.entries(usage).filter(([k, v]) => k !== "cost_usd" && typeof v === "number");
  const total = cost ?? usage.cost_usd ?? null;
  return (
    <dl className="divide-y divide-line-2 text-[13px]">
      {rows.map(([k, v]) => {
        const [label, fmt] = USAGE_LABEL[k] ?? [humanize(k), (n: number) => String(Math.round(n * 100) / 100)];
        return (
          <div key={k} className="flex items-center justify-between gap-3 py-1.5">
            <dt className="text-muted">{label}</dt>
            <dd className="font-mono text-ink">{fmt(v)}</dd>
          </div>
        );
      })}
      <div className="flex items-center justify-between gap-3 py-1.5">
        <dt className="font-medium text-ink">Estimated cost</dt>
        <dd className="font-mono font-medium text-ink">{formatCost(total)}</dd>
      </div>
    </dl>
  );
}

function StageTimeline({ stages, startedAt }: { stages: CallDetail["stages"]; startedAt: string | null }) {
  if (!stages.length) return <p className="text-[13px] text-faint">No stages recorded.</p>;
  const start = parseTime(startedAt)?.getTime() ?? parseTime(stages[0].at)?.getTime() ?? 0;
  return (
    <ol className="relative space-y-2.5 border-l border-line pl-4">
      {stages.map((s, i) => {
        const at = parseTime(s.at)?.getTime();
        const offset = at && start ? Math.max(0, (at - start) / 1000) : null;
        const extra = Object.entries(s).filter(([k, v]) => k !== "code" && k !== "at" && v !== null && v !== "" && typeof v !== "object");
        return (
          <li key={i} className="relative">
            <span className="absolute top-1.5 -left-[21px] h-2.5 w-2.5 rounded-full border-2 border-white bg-ink ring-1 ring-line" />
            <div className="flex items-baseline justify-between gap-3">
              <span className="font-mono text-[12.5px] text-ink">{s.code}</span>
              <span className="shrink-0 font-mono text-[11.5px] text-faint">{offset !== null ? `+${offset.toFixed(1)}s` : ""}</span>
            </div>
            {extra.length ? (
              <p className="mt-0.5 truncate text-[12px] text-muted">{extra.map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</p>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

function Transcript({ lines }: { lines: TranscriptLine[] }) {
  if (!lines.length) return <p className="py-10 text-center text-[13px] text-faint">No conversation recorded.</p>;
  return (
    <div className="space-y-2.5">
      {lines.map((t) =>
        t.role === "tool" ? (
          <ActionCard key={t.id} action={actionFromData(t.data, t.text)} className="mx-auto w-[90%]" />
        ) : t.role === "user" || t.role === "assistant" ? (
          <div key={t.id} className={cn("flex flex-col", t.role === "user" ? "items-end" : "items-start")}>
            <div
              className={cn(
                "max-w-[85%] rounded-2xl px-3.5 py-2 text-[14px] leading-[1.45]",
                t.role === "user" ? "rounded-br-md bg-ink text-white" : "rounded-bl-md bg-line-2 text-ink",
              )}
            >
              {t.text}
            </div>
            {t.interrupted ? <span className="mt-1 pl-1 text-[11px] text-faint">cut off by the caller</span> : null}
            {t.data?.filler ? <span className="mt-1 pl-1 text-[11px] text-faint">while a tool ran</span> : null}
          </div>
        ) : (
          <p key={t.id} className="text-center text-[12px] text-faint">
            {t.text}
          </p>
        ),
      )}
    </div>
  );
}

function Card({ title, children, aside }: { title: string; children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-line bg-white">
      <div className="flex items-center justify-between gap-2 border-b border-line-2 px-4 py-2.5">
        <h3 className="text-[13px] font-semibold text-ink">{title}</h3>
        {aside}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

function AnalysisCard({ analysis }: { analysis: NonNullable<CallDetail["analysis"]> }) {
  const entries = Object.entries(analysis.fields ?? {});
  const show = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : typeof v === "boolean" ? (v ? "Yes" : "No") : String(v));
  return (
    <Card title="Analysis" aside={analysis.model ? <span className="font-mono text-[11px] text-faint">{analysis.model}</span> : null}>
      {analysis.summary ? <p className="text-[13.5px] leading-relaxed text-ink-2">{analysis.summary}</p> : null}
      {entries.length ? (
        <dl className={cn("grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px]", analysis.summary && "mt-3")}>
          {entries.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="font-mono text-[12px] text-muted">{key}</dt>
              <dd className={cn("min-w-0 break-words text-ink", key === Object.keys(analysis.fields)[0] && "font-medium")}>{show(value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </Card>
  );
}

function CallDetailView({ detail, onBack }: { detail: CallDetail; onBack: () => void }) {
  const c = detail.call;
  const stack = normalizeStack(c.stack);
  const turnLatencies = detail.turn_latencies_ms ?? [];
  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-line bg-white p-4">
        <button type="button" onClick={onBack} className={cn(buttonClass.ghost, "-ml-2 mb-2 h-7 px-2 text-[12.5px] lg:hidden")}>
          <ArrowLeft size={13} /> All calls
        </button>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-[17px] font-semibold text-ink">
                {c.agent_id ? (
                  <GuardedLink href={`/studio/agents/${encodeURIComponent(c.agent_id)}`} className="hover:underline">
                    {c.agent_name ?? c.agent_id}
                  </GuardedLink>
                ) : (
                  (c.agent_name ?? "Unknown agent")
                )}
              </h2>
              {c.agent_version ? <Badge className="font-mono">v{c.agent_version}</Badge> : null}
              <OutcomeBadge outcome={c.outcome} live={isLive(c)} />
              {c.analysis_outcome ? <Badge tone="info">{humanize(c.analysis_outcome)}</Badge> : null}
            </div>
            <p className="mt-1 text-[12.5px] text-muted">
              {c.channel === "phone" ? `Phone${c.caller_number ? ` · ${c.caller_number}` : ""}` : channelLabel(c.channel)} · {formatDateTime(c.started_at)} ·{" "}
              <span className="font-mono">{c.id.slice(0, 12)}</span>
            </p>
          </div>
        </div>
        {stack ? (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {stackServices(stack).map(({ service, part }) => (
              <span
                key={service}
                className={cn(
                  "inline-flex max-w-full items-center gap-1 truncate rounded-md border px-1.5 py-0.5 font-mono text-[11.5px] text-ink-2",
                  part.mock ? "border-amber-500/30 bg-amber-500/10" : "border-line bg-wash",
                )}
              >
                <span className="text-faint">{SERVICE_LABEL[service]}</span> {part.provider}
                {part.detail ? <span className="truncate text-muted">· {part.detail}</span> : null}
                {part.mock ? <span className="text-amber-500">(mock)</span> : null}
              </span>
            ))}
          </div>
        ) : null}
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <Metric label="Duration" value={isLive(c) ? "live" : formatSeconds(c.duration_secs)} />
          <Metric label="Turns" value={String(c.turn_count)} />
          <Metric label="Response p50" value={formatMs(c.latency_p50_ms)} hint={`p95 ${formatMs(c.latency_p95_ms)}`} />
          <Metric label="Est. cost" value={formatCost(c.estimated_cost_usd ?? detail.usage?.cost_usd)} />
        </div>
        {c.latency_p95_ms ? <p className="mt-2 text-[12px] text-faint">p95 response {formatMs(c.latency_p95_ms)}</p> : null}
      </div>

      {detail.recording ? (
        <Card title="Recording" aside={<span className="text-[11.5px] text-faint">caller left · agent right</span>}>
          <AuthedAudio path={`/api/calls/${encodeURIComponent(c.id)}/recording`} />
        </Card>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <Card title="Transcript" aside={isLive(c) ? <span className="text-[12px] text-faint">Updating every 5 s</span> : null}>
          <div className="scrollbar-thin max-h-[640px] overflow-y-auto pr-1">
            <Transcript lines={detail.transcript} />
          </div>
        </Card>
        <div className="space-y-4">
          {detail.analysis ? <AnalysisCard analysis={detail.analysis} /> : null}
          {detail.turn_log?.turns.length ? (
            <Card title="Turn-taking" aside={<span className="text-[11.5px] text-faint">per caller turn</span>}>
              <TurnTimeline log={detail.turn_log} flags={detail.flags ?? []} labels={detail.labels ?? []} callId={c.id} canPlay={Boolean(detail.recording)} />
            </Card>
          ) : null}
          <Card title="Latency by stage" aside={<span className="text-[11.5px] text-faint">median per call</span>}>
            <StageLatency latency={detail.latency ?? {}} />
          </Card>
          <Card title="Response time per turn">
            <TurnLatencies values={turnLatencies} />
          </Card>
          <Card title="Stages">
            <StageTimeline stages={detail.stages ?? []} startedAt={c.started_at} />
          </Card>
          <Card title="Usage">
            <Usage usage={detail.usage ?? {}} cost={c.estimated_cost_usd} />
          </Card>
        </div>
      </div>
    </div>
  );
}

// ── Page ──────────────────────────────────────────────────────────────────────
/** /studio/calls: every call (optionally one agent's), with a full report for the selected one. */
export function CallsView({ initialAgentId, initialCallId }: { initialAgentId: string | null; initialCallId: string | null }) {
  const { handleError } = useStudio();
  const [agentId, setAgentId] = useState<string | null>(initialAgentId);
  const [selected, setSelected] = useState<string | null>(initialCallId);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [calls, setCalls] = useState<CallSummary[] | null>(null);
  const [detail, setDetail] = useState<CallDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    api<{ agents: AgentSummary[] }>("/api/agents")
      .then((r) => setAgents(r.agents))
      .catch(() => {});
  }, []);

  const loadCalls = useCallback(async () => {
    setRefreshing(true);
    try {
      const q = new URLSearchParams({ limit: "100" });
      if (agentId) q.set("agent_id", agentId);
      const r = await api<{ calls: CallSummary[] }>(`/api/calls?${q}`);
      setCalls(r.calls);
      setError(null);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setRefreshing(false);
    }
  }, [agentId, handleError]);

  // Load on filter change; keep polling while any listed call is still live.
  const anyLive = (calls ?? []).some(isLive);
  useEffect(() => {
    const first = setTimeout(loadCalls, 0);
    const id = anyLive ? setInterval(loadCalls, POLL_MS) : null;
    return () => {
      clearTimeout(first);
      if (id) clearInterval(id);
    };
  }, [loadCalls, anyLive]);

  // Desktop: open the newest call when nothing is selected.
  useEffect(() => {
    if (selected || !calls?.length) return;
    if (window.matchMedia("(min-width: 1024px)").matches) {
      const id = setTimeout(() => setSelected(calls[0].id), 0);
      return () => clearTimeout(id);
    }
  }, [calls, selected]);

  const detailLive = detail ? isLive(detail.call) : false;
  useEffect(() => {
    if (!selected) return;
    let alive = true;
    const fetchDetail = () =>
      api<CallDetail>(`/api/calls/${encodeURIComponent(selected)}`)
        .then((d) => {
          if (!alive) return;
          setDetail(d);
          setDetailError(null);
        })
        .catch((e) => alive && setDetailError(handleError(e)));
    const first = setTimeout(fetchDetail, 0);
    const id = detailLive ? setInterval(fetchDetail, POLL_MS) : null;
    return () => {
      alive = false;
      clearTimeout(first);
      if (id) clearInterval(id);
    };
  }, [selected, detailLive, handleError]);

  const select = (id: string | null) => {
    setSelected(id);
    if (id !== detail?.call.id) setDetail(null);
    setQuery(agentId, id);
  };

  const filter = (id: string | null) => {
    setAgentId(id);
    setSelected(null);
    setDetail(null);
    setCalls(null);
    setQuery(id, null);
  };

  const agentOptions = useMemo(() => {
    const list = agents.map((a) => ({ id: a.id, name: a.name }));
    if (agentId && !list.some((a) => a.id === agentId)) list.unshift({ id: agentId, name: agentId });
    return list;
  }, [agents, agentId]);

  const shownDetail = detail && detail.call.id === selected ? detail : null;

  return (
    <main className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-ink">Calls</h1>
          <p className="mt-1 text-[14px] text-muted">Transcripts, tool calls, latency per stage and cost for every call.</p>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="agent-filter" className="sr-only">
            Filter by agent
          </label>
          <div className="w-[220px] max-w-[60vw]">
            <SelectInput id="agent-filter" value={agentId ?? ""} onChange={(e) => filter(e.target.value || null)}>
              <option value="">All agents</option>
              {agentOptions.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </SelectInput>
          </div>
          <button type="button" onClick={loadCalls} disabled={refreshing} className={buttonClass.secondary} aria-label="Refresh">
            <RefreshCw size={14} className={cn(refreshing && "animate-spin")} />
          </button>
        </div>
      </div>

      {error ? <ErrorNote className="mt-5">{error}</ErrorNote> : null}

      <div className="mt-5 grid gap-5 lg:grid-cols-[360px_minmax(0,1fr)]">
        <section aria-label="Call list" className={cn("min-w-0", selected && "hidden lg:block")}>
          <div className="overflow-hidden rounded-xl border border-line bg-white lg:sticky lg:top-[72px]">
            <div className="flex items-center justify-between border-b border-line-2 px-4 py-2.5 text-[12px] text-faint">
              <span>{calls ? `${calls.length} call${calls.length === 1 ? "" : "s"}` : "Loading…"}</span>
              {anyLive ? <span className="text-brand-700">Live calls · auto-refreshing</span> : null}
            </div>
            {calls === null ? (
              <div className="space-y-2 p-4">
                {Array.from({ length: 5 }).map((_, i) => (
                  <Skeleton key={i} className="h-12" />
                ))}
              </div>
            ) : calls.length === 0 ? (
              <div className="px-5 py-14 text-center">
                <p className="text-[14px] font-medium text-ink">No calls yet</p>
                <p className="mt-1 text-[13px] text-muted">Start a test call from an agent&apos;s editor and it will show up here.</p>
              </div>
            ) : (
              <ul className="scrollbar-thin max-h-[calc(100vh-200px)] divide-y divide-line-2 overflow-y-auto">
                {calls.map((c) => (
                  <CallRow key={c.id} call={c} selected={c.id === selected} onSelect={() => select(c.id)} showAgent={!agentId} />
                ))}
              </ul>
            )}
          </div>
        </section>

        <section aria-label="Call report" className={cn("min-w-0", !selected && "hidden lg:block")}>
          {detailError && !shownDetail ? (
            <ErrorNote>{detailError}</ErrorNote>
          ) : shownDetail ? (
            <CallDetailView detail={shownDetail} onBack={() => select(null)} />
          ) : selected ? (
            <div className="space-y-4">
              <Skeleton className="h-36 rounded-xl" />
              <Skeleton className="h-96 rounded-xl" />
            </div>
          ) : (
            <div className="grid h-64 place-items-center rounded-xl border border-dashed border-line text-[13.5px] text-faint">
              Select a call to see its report.
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
