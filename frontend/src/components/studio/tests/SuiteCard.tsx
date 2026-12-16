"use client";

import { Pencil } from "lucide-react";
import { useState } from "react";
import { api } from "@/lib/api";
import type { EvalExpectation, EvalScenario, EvalSuiteView } from "@/lib/types";
import { cn } from "@/lib/utils";
import { humanize } from "../format";
import { Card } from "../quality/Card";
import { useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, SelectInput, TextArea } from "../ui";

function starter(agentId: string) {
  return `suite: my_tests
agent_id: ${agentId}
runs: 3          # each scenario runs this many times by default (LLMs vary)
max_turns: 12

scenarios:
  - id: happy_path
    caller: |
      Who the simulated caller is, what they want and how they talk.
    # Voice runs can add lines: ["Hello", "Wait | I need to check"]
    # or interrupt: {on_turn: 1, after_secs: 1.5, line: "Wait!"}
    expect:
      tools: []            # e.g. [{name: update_order, arguments: {action: confirm}, reason: why, optional}]
      must_say: []         # regexes that must each match an agent reply
      never_says: []       # regexes the agent must never say, or {pattern, reason}
      max_agent_turns: 8
`;
}

function expectations(e: EvalExpectation): string[] {
  const args = (a: Record<string, unknown>) => Object.values(a).map(String).join(", ");
  return [
    ...e.tools.map((t) => `calls ${t.name}${Object.keys(t.arguments).length ? `(${args(t.arguments)})` : ""}`),
    ...e.no_tools.map((t) => `never calls ${t}`),
    ...(e.never_calls ?? []).map((t) => `never calls ${t.name}(${args(t.arguments)})`),
    ...Object.entries(e.analysis).map(([k, v]) => `${humanize(k)}: ${String(v)}`),
    ...(e.must_say ?? []).map((pattern) => `says /${pattern}/`),
    ...(e.never_says.length ? [`never says ${e.never_says.length} pattern${e.never_says.length > 1 ? "s" : ""}`] : []),
    ...Object.entries(e.max_says ?? {}).map(([p, n]) => `/${p}/ at most ${n}×`),
    ...(e.max_agent_turns ? [`≤ ${e.max_agent_turns} turns`] : []),
  ];
}

function Scenario({ s }: { s: EvalScenario }) {
  return (
    <li className="py-2.5">
      <p className="font-mono text-[12.5px] text-ink">{s.id}</p>
      <p className="mt-0.5 line-clamp-2 text-[13px] text-muted" title={s.caller}>
        {s.description || s.caller}
      </p>
      <div className="mt-1.5 flex flex-wrap gap-1">
        {s.opens_with && <Badge>Speaks over greeting</Badge>}
        {!!s.lines?.length && <Badge>{s.lines.length} scripted voice turns</Badge>}
        {s.interrupt && <Badge>Interrupts after {s.interrupt.after_secs}s</Badge>}
        {expectations(s.expect).map((x) => (
          <Badge key={x}>{x}</Badge>
        ))}
      </div>
    </li>
  );
}

export function SuiteCard({
  agentId,
  suite,
  templates,
  onSaved,
}: {
  agentId: string;
  suite: EvalSuiteView | null;
  templates: string[];
  onSaved: (suite: EvalSuiteView) => void;
}) {
  const { handleError, readOnly } = useStudio();
  const [draft, setDraft] = useState<string | null>(null);
  const [template, setTemplate] = useState(templates[0] ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const base = `/api/agents/${encodeURIComponent(agentId)}/evals/suite`;

  const call = async (path: string, method: "PUT" | "POST", body: unknown) => {
    setBusy(true);
    setError(null);
    try {
      onSaved(await api<EvalSuiteView>(path, { method, body }));
      setDraft(null);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setBusy(false);
    }
  };

  const editing = draft !== null;
  return (
    <Card
      title={suite?.suite ? `Suite: ${suite.suite}` : "Test suite"}
      aside={
        suite && !editing ? (
          <button type="button" onClick={() => setDraft(suite.yaml)} disabled={readOnly} className={cn(buttonClass.ghost, "h-8 px-2.5 text-[12.5px]")}>
            <Pencil size={13} />
            Edit YAML
          </button>
        ) : null
      }
    >
      {error ? <ErrorNote className="mb-3">{error}</ErrorNote> : null}
      {editing ? (
        <div className="space-y-2">
          <TextArea
            aria-label="Suite YAML"
            rows={22}
            spellCheck={false}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            className="font-mono text-[12.5px] leading-relaxed"
          />
          <div className="flex justify-end gap-2">
            <button type="button" className={buttonClass.ghost} onClick={() => (setDraft(null), setError(null))} disabled={busy}>
              Cancel
            </button>
            <button type="button" className={buttonClass.primary} onClick={() => call(base, "PUT", { yaml: draft })} disabled={busy}>
              {busy ? "Saving…" : "Save suite"}
            </button>
          </div>
        </div>
      ) : !suite ? (
        <div className="space-y-3 text-[13px] text-muted">
          <p>
            No tests yet. Each test is a simulated caller with a goal, and what the agent must do: tools to call, things never to
            say, how the post-call analysis should come out.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            {templates.length ? (
              <>
                <div className="w-[220px]">
                  <SelectInput aria-label="Starter suite" value={template} onChange={(e) => setTemplate(e.target.value)}>
                    {templates.map((t) => (
                      <option key={t} value={t}>
                        {humanize(t)}
                      </option>
                    ))}
                  </SelectInput>
                </div>
                <button type="button" className={buttonClass.primary} disabled={busy || readOnly || !template} onClick={() => call(`${base}/import`, "POST", { template })}>
                  Start from this suite
                </button>
              </>
            ) : null}
            <button type="button" className={buttonClass.secondary} disabled={readOnly} onClick={() => setDraft(starter(agentId))}>
              Write my own
            </button>
          </div>
        </div>
      ) : suite.error ? (
        <ErrorNote>The saved suite doesn&apos;t parse: {suite.error}</ErrorNote>
      ) : (
        <ul className="divide-y divide-line-2">
          {suite.scenarios.map((s) => (
            <Scenario key={s.id} s={s} />
          ))}
        </ul>
      )}
    </Card>
  );
}
