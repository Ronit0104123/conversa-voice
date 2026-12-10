"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { lineDiff } from "@/lib/diff";
import type { AgentConfig, EvalRun } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useStudio } from "../StudioShell";
import { buttonClass, ErrorNote } from "../ui";

const pct = (rate: number | null | undefined) => (rate == null ? "–" : `${Math.round(rate * 100)}%`);

const VERDICT = {
  better: { tone: "border-brand-200 bg-brand-50", text: "Passes more, and no scenario got worse." },
  same: { tone: "border-line-2 bg-wash", text: "No better than the current prompt, so it can't be applied." },
  worse: { tone: "border-coral-500/25 bg-coral-500/[0.06]", text: "Some scenarios got worse, so it can't be applied:" },
} as const;

function PromptDiff({ before, after }: { before: string; after: string }) {
  const lines = useMemo(() => lineDiff(before, after), [before, after]);
  return (
    <pre className="scrollbar-thin max-h-[360px] overflow-auto rounded-lg border border-line-2 bg-wash p-2 text-[12px] leading-relaxed whitespace-pre-wrap">
      {lines.map((l, i) => (
        <div
          key={i}
          className={cn(
            "px-1",
            l.kind === "added" && "bg-brand-50 text-brand-800",
            l.kind === "removed" && "bg-coral-500/10 text-coral-500 line-through",
            l.kind === "same" && "text-muted",
          )}
        >
          {l.kind === "added" ? "+ " : l.kind === "removed" ? "− " : "  "}
          {l.text || " "}
        </div>
      ))}
    </pre>
  );
}

/** A draft prompt, how it did against the run it came from, and Apply. */
export function DraftView({ run }: { run: EvalRun }) {
  const { handleError, readOnly } = useStudio();
  const [before, setBefore] = useState<string | null>(null);
  const [applied, setApplied] = useState<number | null>(run.applied_version ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const draft = run.candidate;
  const comparison = run.comparison;

  useEffect(() => {
    api<{ config: AgentConfig }>(`/api/agents/${encodeURIComponent(run.agent_id)}/versions/${run.agent_version}`)
      .then((r) => setBefore(r.config.system_prompt))
      .catch((e) => setError(handleError(e)));
  }, [run.agent_id, run.agent_version, handleError]);

  const apply = async () => {
    setBusy(true);
    setError(null);
    try {
      setApplied((await api<{ version: number }>(`/api/evals/runs/${encodeURIComponent(run.id)}/apply`, { method: "POST" })).version);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setBusy(false);
    }
  };

  if (!draft) return null;
  return (
    <div className="space-y-3">
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {comparison ? (
        <div className={cn("flex flex-wrap items-center justify-between gap-3 rounded-lg border px-3 py-2.5 text-[13px]", VERDICT[comparison.verdict].tone)}>
          <div className="min-w-0">
            <p className="font-medium text-ink">
              Passed {pct(comparison.pass_rate.before)} → {pct(comparison.pass_rate.after)}
            </p>
            <p className="mt-0.5 text-muted">
              {VERDICT[comparison.verdict].text} {comparison.worse.join(", ")}
            </p>
            {Object.entries(comparison.rechecked ?? {}).map(([scenario, again]) => (
              <p key={scenario} className="mt-0.5 text-[12px] text-faint">
                {scenario} dipped, so it ran again on both prompts: {pct(again.before)} → {pct(again.after)}.{" "}
                {again.after != null && again.after >= (again.before ?? 0) ? "It didn't happen again, so it counts as chance." : "It happened again."}
              </p>
            ))}
          </div>
          {comparison.verdict === "better" ? (
            applied ? (
              <p className="text-[13px] text-ink-2">Saved as v{applied}. Run the tests again on it to confirm.</p>
            ) : (
              <button type="button" className={buttonClass.primary} onClick={apply} disabled={busy || readOnly}>
                {busy ? "Saving…" : "Apply as new version"}
              </button>
            )
          ) : null}
        </div>
      ) : null}

      <div className="text-[13px] text-ink-2">
        <p>{draft.diagnosis}</p>
        {draft.changes.length ? (
          <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-muted">
            {draft.changes.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        ) : null}
        <p className="mt-1 text-[11.5px] text-faint">Drafted by {draft.model}</p>
      </div>

      {comparison ? (
        <table className="w-full text-left text-[12.5px]">
          <thead className="text-[11.5px] text-faint">
            <tr className="border-b border-line-2">
              <th className="py-1.5 pr-3 font-medium">Scenario</th>
              <th className="py-1.5 pr-3 font-medium">Before</th>
              <th className="py-1.5 font-medium">With the draft</th>
            </tr>
          </thead>
          <tbody className="font-mono text-ink-2">
            {comparison.scenarios.map((s) => (
              <tr key={s.scenario} className="border-b border-line-2 last:border-0">
                <td className="py-1.5 pr-3">{s.scenario}</td>
                <td className="py-1.5 pr-3">{pct(s.before)}</td>
                <td className={cn("py-1.5", s.before != null && s.after < s.before && "text-coral-500", s.before != null && s.after > s.before && "text-brand-700")}>
                  {pct(s.after)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      <details>
        <summary className="cursor-pointer text-[12.5px] text-brand-700">Prompt changes</summary>
        <div className="mt-2">{before == null ? null : <PromptDiff before={before} after={draft.system_prompt} />}</div>
      </details>
    </div>
  );
}
