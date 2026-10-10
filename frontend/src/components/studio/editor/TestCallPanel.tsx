"use client";

import { ArrowRight, ChevronRight } from "lucide-react";
import dynamic from "next/dynamic";
import { useState } from "react";
import { cn } from "@/lib/utils";
import { GuardedLink, useStudio } from "../StudioShell";
import { TextInput } from "../ui";

function PanelSkeleton() {
  return <div className="h-[520px] w-full animate-pulse rounded-2xl border border-line bg-white" />;
}

const TestCall = dynamic(() => import("../TestCall"), { ssr: false, loading: PanelSkeleton });

const SUGGESTIONS = [
  { label: "Interrupt", say: "talk over the agent to test barge-in" },
  { label: "Pause", say: "stay silent to hear the idle check-in" },
  { label: "Tools", say: "ask for something that needs a tool" },
];

/**
 * Sticky right-hand panel: call the agent's saved version from the browser.
 * With unsaved edits the button becomes "Save & test" and saves first.
 */
export function TestCallPanel({
  agentId,
  agentName,
  version,
  dirty,
  variableNames,
  defaults,
  onSave,
  callable = true,
}: {
  agentId: string;
  agentName: string;
  version: number;
  dirty: boolean;
  variableNames: string[];
  defaults: Record<string, string>;
  onSave: () => Promise<boolean>;
  /** False when a read-only visitor opens a private agent (the server would refuse the call). */
  callable?: boolean;
}) {
  const { token } = useStudio();
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [lastCallId, setLastCallId] = useState<string | null>(null);
  const variables = Object.fromEntries(Object.entries(overrides).filter(([, v]) => v.trim()));

  return (
    <div className="space-y-3">
      <div className="flex items-baseline justify-between gap-2 px-1">
        <h2 className="text-[14px] font-semibold text-ink">Test call</h2>
        <span className="text-[12px] text-faint">{dirty ? "Unsaved edits are saved first" : `Calls v${version}`}</span>
      </div>

      {variableNames.length ? (
        <details className="group rounded-xl border border-line bg-white">
          <summary className="flex cursor-pointer list-none items-center gap-2 px-3.5 py-2.5 text-[13px] font-medium text-ink select-none [&::-webkit-details-marker]:hidden">
            <ChevronRight size={14} className="text-faint transition-transform group-open:rotate-90" />
            Variables for this call
            {Object.keys(variables).length ? <span className="text-[12px] font-normal text-muted">({Object.keys(variables).length} set)</span> : null}
          </summary>
          <div className="space-y-2 border-t border-line-2 p-3.5">
            {variableNames.map((name) => (
              <label key={name} className="grid grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] items-center gap-2">
                <span className="truncate font-mono text-[12.5px] text-ink-2">{name}</span>
                <TextInput
                  value={overrides[name] ?? ""}
                  placeholder={defaults[name] || "(empty)"}
                  onChange={(e) => setOverrides((o) => ({ ...o, [name]: e.target.value }))}
                  className="h-8 text-[13px]"
                />
              </label>
            ))}
          </div>
        </details>
      ) : null}

      {!callable ? (
        <div className="rounded-xl border border-dashed border-line bg-white p-5 text-[13.5px] leading-relaxed text-muted">
          Test calls to this agent need the admin token. In this read-only demo you can call the public demo agent on
          the landing page, or open it here.
        </div>
      ) : (
      <TestCall
        agentId={agentId}
        adminToken={token || undefined}
        variables={variables}
        agentName={agentName}
        subtitle={dirty ? "Unsaved changes" : `Version ${version}`}
        suggestions={SUGGESTIONS}
        beforeStart={dirty ? onSave : undefined}
        startLabel={dirty ? "Save & test" : "Start test call"}
        onCallEnded={setLastCallId}
        compact
        className="h-[min(600px,calc(100vh-180px))] min-h-[460px]"
      />
      )}

      <div className={cn("flex items-center justify-between gap-2 px-1 text-[12.5px]", !lastCallId && "text-faint")}>
        {lastCallId ? (
          <GuardedLink
            href={`/studio/calls?agent=${encodeURIComponent(agentId)}&call=${encodeURIComponent(lastCallId)}`}
            className="inline-flex items-center gap-1 font-medium text-ink hover:underline"
          >
            View the call report <ArrowRight size={13} />
          </GuardedLink>
        ) : (
          <span>Test calls show up in Calls with their transcript and latency.</span>
        )}
      </div>
    </div>
  );
}
