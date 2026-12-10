"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AgentEvals, AgentSummary, EvalRun, EvalSuiteView } from "@/lib/types";
import { useStudio } from "../StudioShell";
import { ErrorNote, SelectInput, Skeleton } from "../ui";
import { RunsCard } from "./RunsCard";
import { SuiteCard } from "./SuiteCard";

const POLL_MS = 2000;

export function TestsView({ initialAgentId }: { initialAgentId: string | null }) {
  const { handleError } = useStudio();
  const [agents, setAgents] = useState<AgentSummary[] | null>(null);
  const [agentId, setAgentId] = useState<string | null>(initialAgentId);
  const [data, setData] = useState<AgentEvals | null>(null);
  const [error, setError] = useState<string | null>(null);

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
    try {
      setData(await api<AgentEvals>(`/api/agents/${encodeURIComponent(agentId)}/evals`));
      setError(null);
    } catch (e) {
      setError(handleError(e));
    }
  }, [agentId, handleError]);

  useEffect(() => {
    const id = setTimeout(load, 0);
    return () => clearTimeout(id);
  }, [load]);

  const running = data?.runs.some((r) => r.status === "running");
  useEffect(() => {
    if (!running) return;
    const id = setInterval(load, POLL_MS);
    return () => clearInterval(id);
  }, [running, load]);

  const pick = (id: string) => {
    setAgentId(id);
    setData(null);
    window.history.replaceState(null, "", `/studio/tests?agent=${encodeURIComponent(id)}`);
  };

  const setSuite = (suite: EvalSuiteView) => setData((d) => (d ? { ...d, suite } : d));
  const addRun = (run: EvalRun) => setData((d) => (d ? { ...d, runs: [run, ...d.runs] } : d));

  const blocker = !data
    ? null
    : !data.llm_ready
      ? "Tests call the LLM for both the agent and the simulated caller: set OPENAI_API_KEY to run them."
      : !data.suite?.scenarios.length
        ? "Add a suite first."
        : null;

  return (
    <main className="mx-auto max-w-[1200px] px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-ink">Tests</h1>
          <p className="mt-1 max-w-[680px] text-[14px] text-muted">
            Simulated callers talk to the agent in text, with its real prompt and tools, and each run is checked against what
            should happen. They catch behaviour problems before real callers do; how it sounds and when it takes turns needs real
            calls (see Quality).
          </p>
        </div>
        <div className="w-[220px] max-w-[60vw]">
          <label htmlFor="tests-agent" className="sr-only">
            Agent
          </label>
          <SelectInput id="tests-agent" value={agentId ?? ""} onChange={(e) => pick(e.target.value)} disabled={!agents?.length}>
            {(agents ?? []).map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </SelectInput>
        </div>
      </div>

      {error ? <ErrorNote className="mt-5">{error}</ErrorNote> : null}

      {!data || !agentId ? (
        <div className="mt-5 space-y-4">
          <Skeleton className="h-40 rounded-xl" />
          <Skeleton className="h-32 rounded-xl" />
        </div>
      ) : (
        <div className="mt-5 grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
          <SuiteCard key={`suite-${agentId}`} agentId={agentId} suite={data.suite} templates={data.templates} onSaved={setSuite} />
          <RunsCard
            key={`runs-${agentId}`}
            agentId={agentId}
            runs={data.runs}
            canRun={!blocker}
            blocker={blocker}
            voice={data.voice}
            onStarted={addRun}
          />
        </div>
      )}
    </main>
  );
}
