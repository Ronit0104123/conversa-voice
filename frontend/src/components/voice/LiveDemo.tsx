"use client";

import { CircleAlert } from "lucide-react";
import { LiveCall } from "./LiveCall";
import { VoiceProvider } from "./VoiceProvider";

export default function LiveDemo({ compact = false }: { compact?: boolean }) {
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
      <LiveCall compact={compact} />
    </VoiceProvider>
  );
}
