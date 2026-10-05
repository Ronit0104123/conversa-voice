"use client";

import { PipecatClient } from "@pipecat-ai/client-js";
import { PipecatClientAudio, PipecatClientProvider } from "@pipecat-ai/client-react";
import { SmallWebRTCTransport } from "@pipecat-ai/small-webrtc-transport";
import { useEffect, useState, type ReactNode } from "react";

/**
 * One PipecatClient for the page plus the <audio> sink that plays the agent's
 * voice. Browser-only: load it through next/dynamic with `ssr: false`.
 */
export function VoiceProvider({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new PipecatClient({
        transport: new SmallWebRTCTransport(),
        enableMic: true,
        enableCam: false,
      }),
  );

  useEffect(() => {
    return () => {
      void client.disconnect().catch(() => {});
    };
  }, [client]);

  return (
    <PipecatClientProvider client={client}>
      {children}
      <PipecatClientAudio />
    </PipecatClientProvider>
  );
}
