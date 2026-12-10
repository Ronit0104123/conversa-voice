"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AgentAsr, AsrScore } from "@/lib/types";
import { GuardedLink, useStudio } from "../StudioShell";
import { ErrorNote, Skeleton } from "../ui";
import { Card } from "./Card";

const pct = (rate: number | null) => (rate == null ? "–" : `${(rate * 100).toFixed(rate < 0.1 && rate > 0 ? 1 : 0)}%`);

function Scores({ label, s }: { label: string; s: AsrScore }) {
  return (
    <div className="grid grid-cols-3 gap-2">
      <div className="rounded-lg border border-line-2 bg-wash px-3 py-2">
        <p className="text-[11.5px] text-faint">{label}</p>
        <p className="mt-0.5 font-mono text-[15px] text-ink">{s.cases}</p>
        <p className="text-[11px] text-faint">corrected turns</p>
      </div>
      <div className="rounded-lg border border-line-2 bg-wash px-3 py-2">
        <p className="text-[11.5px] text-faint">Word error rate</p>
        <p className="mt-0.5 font-mono text-[15px] text-ink">{pct(s.wer)}</p>
        <p className="text-[11px] text-faint">{s.words} words</p>
      </div>
      <div className="rounded-lg border border-line-2 bg-wash px-3 py-2">
        <p className="text-[11.5px] text-faint">Entities right</p>
        <p className="mt-0.5 font-mono text-[15px] text-ink">{pct(s.entity_accuracy)}</p>
        <p className="text-[11px] text-faint">{s.entities} numbers and keyterms</p>
      </div>
    </div>
  );
}

/** How the live transcripts did on the turns reviewers corrected, and the keyterms those corrections suggest. */
export function AsrCard({ agentId }: { agentId: string }) {
  const { handleError } = useStudio();
  const [asr, setAsr] = useState<AgentAsr | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api<AgentAsr>(`/api/agents/${encodeURIComponent(agentId)}/asr`)
      .then((r) => live && setAsr(r))
      .catch((e) => live && setError(handleError(e)));
    return () => {
      live = false;
    };
  }, [agentId, handleError]);

  return (
    <Card title="Speech recognition" aside={<span className="text-[11.5px] text-faint">on turns reviewers corrected</span>}>
      {error ? (
        <ErrorNote>{error}</ErrorNote>
      ) : !asr ? (
        <Skeleton className="h-16 rounded-lg" />
      ) : !asr.live.cases ? (
        <p className="text-[13px] text-muted">
          No corrected transcripts yet. Correct misheard turns in{" "}
          <GuardedLink href="/studio/review" className="text-brand-700 hover:underline">
            Review
          </GuardedLink>{" "}
          and this shows how far off the live transcripts were, and which words to add as keyterms.
        </p>
      ) : (
        <div className="space-y-3">
          <Scores label="Live transcripts" s={asr.live} />
          {asr.second_pass.cases ? <Scores label="Gemini, second listen" s={asr.second_pass} /> : null}
          {asr.suggestions.length ? (
            <div className="text-[13px] text-ink-2">
              <span className="text-muted">Missed words worth a keyterm: </span>
              {asr.suggestions.map((s, i) => (
                <span key={s.term}>
                  {i ? ", " : ""}
                  <span className="font-medium text-ink" title={s.in_prompt ? "Also in the agent's prompt" : undefined}>
                    {s.term}
                  </span>
                  <span className="text-faint"> ×{s.count}</span>
                </span>
              ))}
              .{" "}
              <GuardedLink href={`/studio/agents/${encodeURIComponent(agentId)}#models`} className="text-brand-700 hover:underline">
                Add them in the editor
              </GuardedLink>
            </div>
          ) : (
            <p className="text-[13px] text-muted">No missed words worth a keyterm in the corrections so far.</p>
          )}
        </div>
      )}
    </Card>
  );
}
