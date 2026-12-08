"use client";

import type { ReactNode } from "react";
import type { AgentConfig, Catalog } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Apply a change to the draft config. */
export type ConfigUpdate = (fn: (config: AgentConfig) => AgentConfig) => void;

export type SectionProps = {
  config: AgentConfig;
  update: ConfigUpdate;
  catalog: Catalog | null;
};

/** Patch one nested block (stt, llm, call…) of the config. */
export function patchBlock<K extends "stt" | "llm" | "tts" | "turn_taking" | "call" | "webhooks">(
  update: ConfigUpdate,
  key: K,
  patch: Partial<AgentConfig[K]>,
) {
  update((c) => ({ ...c, [key]: { ...c[key], ...patch } }));
}

export const SECTIONS = [
  { id: "agent", label: "Agent" },
  { id: "models", label: "Voice & models" },
  { id: "turns", label: "Turn-taking" },
  { id: "behaviour", label: "Call behaviour" },
  { id: "tools", label: "Tools" },
  { id: "analysis", label: "Analysis" },
  { id: "deploy", label: "Webhooks & deploy" },
] as const;

export type SectionId = (typeof SECTIONS)[number]["id"];

/** Which editor section a validation error path belongs to. */
export function sectionForPath(path: string): SectionId {
  const head = path.split(/[.[]/)[0];
  if (["stt", "llm", "tts"].includes(head)) return "models";
  if (head === "turn_taking") return "turns";
  if (head === "call") return "behaviour";
  if (head === "tools") return "tools";
  if (head === "analysis") return "analysis";
  if (["webhooks", "phone_numbers", "is_public"].includes(head)) return "deploy";
  return "agent";
}

export function Section({
  id,
  title,
  description,
  actions,
  children,
}: {
  id: SectionId;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="scroll-mt-32 rounded-xl border border-line bg-white">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line-2 px-4 py-3.5 sm:px-5">
        <div className="min-w-0">
          <h2 id={`${id}-title`} className="text-[15px] font-semibold text-ink">
            {title}
          </h2>
          {description ? <p className="mt-0.5 text-[13px] leading-snug text-muted">{description}</p> : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </header>
      <div className="space-y-5 px-4 py-5 sm:px-5">{children}</div>
    </section>
  );
}

/** A bordered sub-panel inside a section. */
export function Panel({ title, aside, children, className }: { title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <div className={cn("rounded-lg border border-line-2 bg-white", className)}>
      {title ? (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line-2 bg-wash/60 px-4 py-2.5">
          <div className="text-[13px] font-semibold text-ink">{title}</div>
          {aside}
        </div>
      ) : null}
      <div className="space-y-4 p-4">{children}</div>
    </div>
  );
}

export const TOOL_NAME = /^[a-zA-Z_][a-zA-Z0-9_]{0,63}$/;
export const VARIABLE_NAME = /^[a-zA-Z_][a-zA-Z0-9_]*$/;
