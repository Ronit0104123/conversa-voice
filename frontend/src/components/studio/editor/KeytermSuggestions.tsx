"use client";

import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { AgentAsr, KeytermSuggestion } from "@/lib/types";

function hint(s: KeytermSuggestion): string {
  const ex = s.examples?.[0];
  const times = `missed in ${s.count} corrected turn${s.count === 1 ? "" : "s"}`;
  return ex ? `${times}, e.g. heard "${ex.heard}" for "${ex.said}"` : times;
}

/** Words reviewers had to correct, offered as keyterms (one click adds; saving makes the version). */
export function KeytermSuggestions({ agentId, keyterms, onAdd }: { agentId: string; keyterms: string[]; onAdd: (term: string) => void }) {
  const [suggestions, setSuggestions] = useState<KeytermSuggestion[]>([]);

  useEffect(() => {
    let live = true;
    api<AgentAsr>(`/api/agents/${encodeURIComponent(agentId)}/asr`)
      .then((r) => live && setSuggestions(r.suggestions))
      .catch(() => live && setSuggestions([])); // optional extra: the editor works without it
    return () => {
      live = false;
    };
  }, [agentId]);

  const have = new Set(keyterms.map((k) => k.trim().toLowerCase()));
  const shown = suggestions.filter((s) => !have.has(s.term.toLowerCase()));
  if (!shown.length) return null;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-1.5">
      <span className="text-[12px] text-faint">From reviewed calls:</span>
      {shown.map((s) => (
        <button
          key={s.term}
          type="button"
          onClick={() => onAdd(s.term)}
          title={hint(s)}
          className="inline-flex h-6 items-center gap-1 rounded-full border border-dashed border-line bg-white px-2 text-[12px] text-ink-2 transition-colors hover:border-brand-500 hover:text-ink"
        >
          <Plus size={11} />
          {s.term}
        </button>
      ))}
    </div>
  );
}
