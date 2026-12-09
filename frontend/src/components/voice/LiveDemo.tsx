"use client";

import { CircleAlert } from "lucide-react";
import { LiveCall, type CallSuggestion } from "./LiveCall";
import { VoiceProvider } from "./VoiceProvider";

const DEMO_SUGGESTIONS: CallSuggestion[] = [
  { label: "Confirm", say: "“हाँ, confirm कर दो”" },
  { label: "Reschedule", say: "“Thursday नहीं, Saturday को भेज दो”" },
  { label: "Switch language", say: "answer in English" },
  { label: "Interrupt", say: "talk over her mid-sentence" },
];

/**
 * The public demo call on the landing page (the `demo` agent). Browser-only:
 * load it through next/dynamic with `ssr: false`.
 */
export default function LiveDemo({
  compact = false,
  suggestions = DEMO_SUGGESTIONS,
}: {
  compact?: boolean;
  suggestions?: CallSuggestion[];
}) {
  // Browsers only expose the microphone on https:// or localhost pages.
  if (!window.isSecureContext || !navigator.mediaDevices) {
    const local = `http://localhost:${window.location.port || "3000"}`;
    return (
      <div className="rounded-2xl border border-line bg-white p-6 text-[14px] text-ink-2">
        <div className="flex items-start gap-2.5">
          <CircleAlert size={18} className="mt-0.5 shrink-0 text-coral-500" />
          <div>
            <p className="font-semibold text-ink">The live demo needs a secure page</p>
            <p className="mt-1.5 leading-relaxed text-muted">
              Browsers only allow the microphone on https:// pages or on localhost. Open{" "}
              <a href={local} className="font-medium text-ink underline underline-offset-2">
                {local}
              </a>{" "}
              on this computer.
            </p>
          </div>
        </div>
      </div>
    );
  }
  return (
    <VoiceProvider>
      <LiveCall
        agentId="demo"
        compact={compact}
        suggestions={suggestions}
        subtitle="Live demo · built on Conversa"
        footnote="Demo calls are logged. Please don't share personal information."
      />
    </VoiceProvider>
  );
}
