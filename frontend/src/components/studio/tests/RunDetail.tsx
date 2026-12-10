"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { EvalRun, EvalSimulatedCall } from "@/lib/types";
import { cn } from "@/lib/utils";
import { humanize } from "../format";
import { useStudio } from "../StudioShell";
import { Badge, ErrorNote, Skeleton } from "../ui";

const SPEAKER: Record<string, string> = { assistant: "Agent", user: "Caller", tool: "Tool" };

function Transcript({ lines }: { lines: EvalSimulatedCall["transcript"] }) {
  return (
    <ol className="mt-2 space-y-1 rounded-lg border border-line-2 bg-wash px-3 py-2 text-[12.5px]">
      {lines.map((l, i) => (
        <li key={i} className="flex gap-2">
          <span className={cn("w-12 shrink-0 text-faint", l.role === "assistant" && "text-brand-700")}>{SPEAKER[l.role] ?? l.role}</span>
          <span className="min-w-0 text-ink-2">{l.text || (l.data ? JSON.stringify(l.data).slice(0, 160) : "")}</span>
        </li>
      ))}
    </ol>
  );
}

function SimulatedCall({ call }: { call: EvalSimulatedCall }) {
  const [open, setOpen] = useState(!call.passed);
  const failed = call.checks.filter((c) => !c.passed);
  return (
    <li className="py-2">
      <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
        <Badge tone={call.passed ? "brand" : "danger"}>{call.passed ? "pass" : "fail"}</Badge>
        <span className="font-mono text-faint">#{call.run}</span>
        <span className="text-muted">
          {call.agent_turns} agent turns · {humanize(call.ended_by)} · {call.seconds}s
        </span>
        <button type="button" onClick={() => setOpen((o) => !o)} className="ml-auto text-[12px] text-brand-700 hover:underline">
          {open ? "Hide transcript" : "Transcript"}
        </button>
      </div>
      {failed.length ? (
        <ul className="mt-1.5 space-y-0.5 text-[12.5px]">
          {failed.map((c) => (
            <li key={c.name} className="text-coral-500">
              ✗ {c.name}
              {c.detail ? <span className="text-muted">: {c.detail}</span> : null}
            </li>
          ))}
        </ul>
      ) : null}
      {call.error ? <p className="mt-1 text-[12.5px] text-coral-500">{call.error}</p> : null}
      {open ? <Transcript lines={call.transcript} /> : null}
    </li>
  );
}

/** Every simulated call of one run, grouped by scenario, failures first. */
export function RunDetail({ runId }: { runId: string }) {
  const { handleError } = useStudio();
  const [run, setRun] = useState<EvalRun | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<EvalRun>(`/api/evals/runs/${encodeURIComponent(runId)}`)
      .then(setRun)
      .catch((e) => setError(handleError(e)));
  }, [runId, handleError]);

  if (error) return <ErrorNote>{error}</ErrorNote>;
  if (!run) return <Skeleton className="h-24 rounded-lg" />;
  if (run.status === "failed") return <ErrorNote>The run failed: {run.error}</ErrorNote>;
  const calls = run.report?.runs ?? [];
  const groups = Object.entries(run.report?.scenarios ?? {}).sort((a, b) => a[1].passed / a[1].runs - b[1].passed / b[1].runs);
  return (
    <div className="space-y-3">
      <p className="text-[12px] text-faint">
        {run.report?.model} · LLM reply p50 {run.report?.llm_latency.p50_ms ?? "–"} ms
      </p>
      {groups.map(([scenario, s]) => (
        <section key={scenario} className="rounded-lg border border-line-2 px-3 py-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-mono text-[12.5px] text-ink">{scenario}</h3>
            <span className={cn("font-mono text-[12px]", s.passed === s.runs ? "text-muted" : "text-coral-500")}>
              {s.passed}/{s.runs} passed
            </span>
          </div>
          <ul className="divide-y divide-line-2">
            {calls
              .filter((c) => c.scenario === scenario)
              .map((c) => (
                <SimulatedCall key={c.run} call={c} />
              ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
