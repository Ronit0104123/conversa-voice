"use client";

import { CircleAlert } from "lucide-react";
import { LiveCall, type LiveCallProps } from "@/components/voice/LiveCall";
import { VoiceProvider } from "@/components/voice/VoiceProvider";

/**
 * Browser-only test call for the agent editor (WebRTC + microphone). Load it
 * through next/dynamic with `ssr: false`.
 */
export default function TestCall(props: LiveCallProps) {
  if (!window.isSecureContext || !navigator.mediaDevices) {
    const local = `http://localhost:${window.location.port || "3000"}`;
    return (
      <div className="flex items-start gap-2.5 rounded-xl border border-line bg-white p-4 text-[13.5px] text-ink-2">
        <CircleAlert size={17} className="mt-0.5 shrink-0 text-coral-500" />
        <p className="leading-relaxed text-muted">
          Test calls need the microphone, which browsers only allow on https:// pages or localhost. Open{" "}
          <a href={local} className="font-medium text-ink underline underline-offset-2">
            {local}
          </a>
          .
        </p>
      </div>
    );
  }
  return (
    <VoiceProvider>
      <LiveCall {...props} />
    </VoiceProvider>
  );
}
