"use client";

import { Play } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { TurnTuningResult, TurnTuningRow, TurnTuningStatus } from "@/lib/types";
import { cn } from "@/lib/utils";
import { formatMs, timeAgo } from "../format";
import { useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, Skeleton } from "../ui";
import { Card } from "./Card";

const POLL_MS = 1500;
const SHOWN_ROWS = 8;

const pct = (rate: number | null | undefined) => (rate == null ? "–" : `${(rate * 100).toFixed(rate > 0 && rate < 0.1 ? 1 : 0)}%`);
const secs = (s: number) => `${s} s`;
const same = (a: TurnTuningRow, b: TurnTuningRow) =>
  a.vad_stop_secs === b.vad_stop_secs && a.smart_turn_max_wait_secs === b.smart_turn_max_wait_secs;

function Progress({ done, total }: { done: number; total: number }) {
  const share = total ? Math.round((done / total) * 100) : 0;
  return (
    <div>
      <p className="text-[13px] text-muted">
        Replaying call {Math.min(done + 1, total)} of {total}…
      </p>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-line-2">
        <div className="h-full rounded-full bg-brand-600 transition-[width]" style={{ width: `${share}%` }} />
      </div>
    </div>
  );
}

function Suggestion({ result, onApply, applying, readOnly }: { result: TurnTuningResult; onApply: (row: TurnTuningRow) => void; applying: boolean; readOnly: boolean }) {
  const best = result.suggestion;
  const current = result.rows.find((r) => r.current);
  if (!best || !current) return <p className="text-[13px] text-muted">{result.reason}</p>;
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-brand-200 bg-brand-50 px-3 py-2.5">
      <div className="min-w-0 text-[13px] text-ink-2">
        <p className="font-medium text-ink">
          VAD stop {secs(best.vad_stop_secs)}, Smart Turn max wait {secs(best.smart_turn_max_wait_secs)}
        </p>
        <p className="mt-0.5 text-muted">
          Cut off {pct(current.cut_off_rate)} → {pct(best.cut_off_rate)} · wait p50 {formatMs(current.wait_p50_ms)} →{" "}
          {formatMs(best.wait_p50_ms)}, p90 {formatMs(current.wait_p90_ms)} → {formatMs(best.wait_p90_ms)}
        </p>
      </div>
      <button type="button" className={buttonClass.primary} onClick={() => onApply(best)} disabled={applying || readOnly}>
        {applying ? "Saving…" : "Apply as new version"}
      </button>
    </div>
  );
}

function Rows({ result }: { result: TurnTuningResult }) {
  const top = result.rows.slice(0, SHOWN_ROWS);
  const current = result.rows.find((r) => r.current);
  const rows = current && !top.includes(current) ? [...top, current] : top;
  return (
    <div className="scrollbar-thin overflow-x-auto">
      <table className="w-full min-w-[560px] text-left text-[13px]">
        <thead className="text-[11.5px] text-faint">
          <tr className="border-b border-line-2">
            <th className="py-2 pr-3 font-medium">VAD stop</th>
            <th className="py-2 pr-3 font-medium">Max wait</th>
            <th className="py-2 pr-3 font-medium">Cut off</th>
            <th className="py-2 pr-3 font-medium">Wait p50</th>
            <th className="py-2 pr-3 font-medium">Wait p90</th>
            <th className="py-2 pr-3 font-medium">Ended by Smart Turn</th>
            <th className="py-2 font-medium" />
          </tr>
        </thead>
        <tbody className="font-mono text-[12.5px] text-ink-2">
          {rows.map((r) => {
            const suggested = result.suggestion && same(r, result.suggestion);
            return (
              <tr key={`${r.vad_stop_secs}-${r.smart_turn_max_wait_secs}`} className={cn("border-b border-line-2 last:border-0", suggested && "bg-brand-50/60")}>
                <td className="py-2 pr-3 text-ink">{secs(r.vad_stop_secs)}</td>
                <td className="py-2 pr-3 text-ink">{secs(r.smart_turn_max_wait_secs)}</td>
                <td className="py-2 pr-3" title={`${r.cut_offs} of ${r.turns} caller turns`}>
                  {pct(r.cut_off_rate)}
                </td>
                <td className="py-2 pr-3">{formatMs(r.wait_p50_ms)}</td>
                <td className="py-2 pr-3">{formatMs(r.wait_p90_ms)}</td>
                <td className="py-2 pr-3">{pct(r.ended_by_model)}</td>
                <td className="py-2 font-sans">
                  {r.current ? <Badge>current</Badge> : suggested ? <Badge tone="brand">suggested</Badge> : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Result({ result }: { result: TurnTuningResult }) {
  const live = result.live;
  return (
    <div className="space-y-3">
      <Rows result={result} />
      <p className="text-[12px] leading-relaxed text-faint">
        On the live calls, the same turns were cut off {pct(live.cut_off_rate)} of the time and decided {formatMs(live.wait_p50_ms)}{" "}
        (p50) after the caller stopped. Waits here are until the turn is decided; the reply also waits for the transcript. Settings
        are ranked by mean wait plus {result.cut_off_cost_secs} s per cut-off. A replay assumes callers spoke as they did, and
        borderline Smart Turn verdicts can flip, so treat small differences as noise.
      </p>
    </div>
  );
}

export function TurnTuning({ agentId }: { agentId: string }) {
  const { handleError, readOnly } = useStudio();
  const [state, setState] = useState<TurnTuningStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);
  const [saved, setSaved] = useState<number | null>(null);
  const path = `/api/agents/${encodeURIComponent(agentId)}/turn-tuning`;

  const load = useCallback(async () => {
    try {
      setState(await api<TurnTuningStatus>(path));
    } catch (e) {
      setError(handleError(e));
    }
  }, [path, handleError]);

  useEffect(() => {
    const id = setTimeout(load, 0);
    return () => clearTimeout(id);
  }, [load]);

  const running = state?.status === "running";
  useEffect(() => {
    if (!running) return;
    const id = setInterval(load, POLL_MS);
    return () => clearInterval(id);
  }, [running, load]);

  const start = async () => {
    setError(null);
    setSaved(null);
    try {
      setState(await api<TurnTuningStatus>(path, { method: "POST" }));
    } catch (e) {
      setError(handleError(e));
    }
  };

  const apply = async (row: TurnTuningRow) => {
    setApplying(true);
    try {
      const r = await api<{ version: number }>(`${path}/apply`, {
        method: "POST",
        body: { vad_stop_secs: row.vad_stop_secs, smart_turn_max_wait_secs: row.smart_turn_max_wait_secs },
      });
      setSaved(r.version);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setApplying(false);
    }
  };

  const result = state?.status === "done" ? state.result : null;
  return (
    <Card
      title="Turn settings"
      aside={
        <button type="button" onClick={start} disabled={running || readOnly || !state} className={cn(buttonClass.secondary, "h-8 px-2.5 text-[12.5px]")}>
          <Play size={13} />
          {result ? "Replay again" : "Replay recorded calls"}
        </button>
      }
    >
      {error ? <ErrorNote className="mb-3">{error}</ErrorNote> : null}
      {!state ? (
        <Skeleton className="h-16 rounded-lg" />
      ) : state.status === "running" ? (
        <Progress done={state.progress.done} total={state.progress.total} />
      ) : state.status === "failed" ? (
        <ErrorNote>The last replay failed: {state.error}</ErrorNote>
      ) : result ? (
        <div className="space-y-3">
          <p className="text-[12.5px] text-muted">
            {result.calls} recorded calls · {result.turns} caller turns · {result.model} · on v{result.agent_version},{" "}
            {timeAgo(result.finished_at)}
          </p>
          {saved ? (
            <p className="rounded-lg border border-line-2 bg-wash px-3 py-2 text-[13px] text-ink-2">
              Saved as v{saved}. New calls use it; replay again once a few have come in to check.
            </p>
          ) : (
            <Suggestion result={result} onApply={apply} applying={applying} readOnly={readOnly} />
          )}
          <Result result={result} />
        </div>
      ) : (
        <p className="text-[13px] text-muted">
          Replays this agent&apos;s newest recorded calls through VAD and Smart Turn with other stop and wait settings, and shows
          how often callers would have been cut off and how long they would have waited. Takes about a second per call.
        </p>
      )}
    </Card>
  );
}
