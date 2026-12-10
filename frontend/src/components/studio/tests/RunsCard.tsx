"use client";

import { Play } from "lucide-react";
import { useState } from "react";
import { api } from "@/lib/api";
import type { EvalRun } from "@/lib/types";
import { cn } from "@/lib/utils";
import { timeAgo } from "../format";
import { Card } from "../quality/Card";
import { useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, Segmented } from "../ui";
import { RunDetail } from "./RunDetail";

type Repeat = "1" | "3";
type Mode = "text" | "voice";

export const passRate = (run: EvalRun) =>
  run.status === "done" && run.pass_rate != null ? `${Math.round(run.pass_rate * 100)}%` : "–";

function Progress({ run }: { run: EvalRun }) {
  const { done, passed, total } = run.progress;
  return (
    <div className="mb-3">
      <p className="text-[13px] text-muted">
        {run.phase === "drafting"
          ? "Drafting a revised prompt from the failures…"
          : `${run.phase === "rechecking" ? "Some scenarios dipped: running them again on both prompts. " : run.kind === "candidate" ? "Testing the draft. " : ""}Simulated call ${Math.min(done + 1, total)} of ${total}, ${passed} passed so far`}
      </p>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-line-2">
        <div className="h-full rounded-full bg-brand-600 transition-[width]" style={{ width: `${total ? (done / total) * 100 : 0}%` }} />
      </div>
    </div>
  );
}

const STATUS_TONE = { done: "neutral", running: "info", failed: "danger", interrupted: "warn" } as const;
const VERDICT_TONE = { better: "brand", same: "neutral", worse: "danger" } as const;

function VoiceNote({ blocker, callerVoice }: { blocker: string | null; callerVoice: string | null }) {
  return (
    <p className="mb-3 rounded-lg border border-line-2 bg-wash px-3 py-2 text-[12.5px] leading-relaxed text-muted">
      {blocker ?? (
        <>
          Each scenario becomes a real call: the caller&apos;s lines are spoken ({callerVoice === "azure" ? "Azure" : "OpenAI"} voices) and
          the agent hears them through its speech-to-text and turn detection, in real time, about a minute per call. Test calls show
          up in Calls with their recording, but stay out of Quality and Review.{" "}
        </>
      )}
      <span className="text-ink-2">
        Real calls are the better test: a synthetic voice is cleaner and steadier than a person on a phone line, so voice tests
        miss problems real callers will find.
      </span>
    </p>
  );
}

export function RunsCard({
  agentId,
  runs,
  canRun,
  blocker,
  voice,
  onStarted,
}: {
  agentId: string;
  runs: EvalRun[];
  canRun: boolean;
  blocker: string | null;
  voice: { blocker: string | null; caller_voice: string | null };
  onStarted: (run: EvalRun) => void;
}) {
  const { handleError, readOnly } = useStudio();
  const [repeat, setRepeat] = useState<Repeat>("1");
  const [mode, setMode] = useState<Mode>("text");
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const running = runs.find((r) => r.status === "running");

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      onStarted(
        await api<EvalRun>(`/api/agents/${encodeURIComponent(agentId)}/evals/runs`, { method: "POST", body: { runs: Number(repeat), mode } }),
      );
    } catch (e) {
      setError(handleError(e));
    } finally {
      setStarting(false);
    }
  };

  return (
    <Card
      title="Runs"
      aside={
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Segmented
            label="How the caller talks"
            value={mode}
            onChange={setMode}
            options={[
              { value: "text", label: "Text", title: "The caller types: fast, tests behaviour" },
              { value: "voice", label: "Voice", title: "The caller speaks through the real pipeline: slower, tests hearing and turn-taking too" },
            ]}
          />
          <Segmented
            label="Runs per scenario"
            value={repeat}
            onChange={setRepeat}
            options={[
              { value: "1", label: "1×", title: "Each scenario once: a quick check" },
              { value: "3", label: "3×", title: "Each scenario three times: steadier, since the LLM varies" },
            ]}
          />
          <button
            type="button"
            onClick={start}
            disabled={!canRun || readOnly || starting || !!running || (mode === "voice" && !!voice.blocker)}
            className={cn(buttonClass.primary, "h-8 px-3 text-[12.5px]")}
          >
            <Play size={13} />
            Run tests
          </button>
        </div>
      }
    >
      {error ? <ErrorNote className="mb-3">{error}</ErrorNote> : null}
      {blocker ? <p className="mb-3 text-[13px] text-muted">{blocker}</p> : null}
      {mode === "voice" ? <VoiceNote blocker={voice.blocker} callerVoice={voice.caller_voice} /> : null}
      {running ? <Progress run={running} /> : null}
      {runs.length ? (
        <div className="scrollbar-thin overflow-x-auto">
          <table className="w-full min-w-[480px] text-left text-[13px]">
            <thead className="text-[11.5px] text-faint">
              <tr className="border-b border-line-2">
                <th className="py-2 pr-3 font-medium">Started</th>
                <th className="py-2 pr-3 font-medium">Version</th>
                <th className="py-2 pr-3 font-medium">Calls</th>
                <th className="py-2 pr-3 font-medium">Passed</th>
                <th className="py-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="text-ink-2">
              {runs.map((r) => (
                <tr
                  key={r.id}
                  onClick={() => r.status === "done" || r.status === "failed" ? setSelected((s) => (s === r.id ? null : r.id)) : undefined}
                  className={cn("cursor-pointer border-b border-line-2 last:border-0 hover:bg-wash", selected === r.id && "bg-wash")}
                >
                  <td className="py-2 pr-3">{timeAgo(r.started_at)}</td>
                  <td className="py-2 pr-3 font-mono text-[12.5px]">
                    v{r.agent_version}
                    {r.kind === "candidate" ? <span className="text-faint"> + draft</span> : null}
                    {r.mode === "voice" ? <span className="text-faint"> · voice</span> : null}
                  </td>
                  <td className="py-2 pr-3 font-mono text-[12.5px]">{r.progress.total}</td>
                  <td className="py-2 pr-3 font-mono text-[12.5px] text-ink">
                    {r.comparison ? `${Math.round((r.comparison.pass_rate.before ?? 0) * 100)}% → ` : ""}
                    {passRate(r)}
                  </td>
                  <td className="py-2">
                    <Badge tone={STATUS_TONE[r.status]}>{r.status}</Badge>
                    {r.comparison ? (
                      <Badge tone={VERDICT_TONE[r.comparison.verdict]} className="ml-1">
                        {r.applied_version ? `applied v${r.applied_version}` : r.comparison.verdict}
                      </Badge>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-[13px] text-muted">No runs yet.</p>
      )}
      {selected ? (
        <div className="mt-4">
          <RunDetail key={selected} runId={selected} busy={!!running} onStarted={(run) => (onStarted(run), setSelected(null))} />
        </div>
      ) : null}
    </Card>
  );
}
