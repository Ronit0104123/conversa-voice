"use client";

import { RTVIEvent } from "@pipecat-ai/client-js";
import { useRTVIClientEvent } from "@pipecat-ai/client-react";
import { useCallback, useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

export type OrbMode = "idle" | "connecting" | "listening" | "thinking" | "speaking";

const BARS = 5;

/**
 * Simple level meter: five bars that follow the mic (listening) or the
 * agent's voice (speaking). Animated via refs, no re-render per frame.
 */
export function VoiceOrb({ mode, size = 120 }: { mode: OrbMode; size?: number }) {
  const local = useRef(0);
  const remote = useRef(0);
  const smoothed = useRef(0);
  const bars = useRef<(HTMLSpanElement | null)[]>([]);

  useRTVIClientEvent(
    RTVIEvent.LocalAudioLevel,
    useCallback((level: number) => {
      local.current = level;
    }, []),
  );
  useRTVIClientEvent(
    RTVIEvent.RemoteAudioLevel,
    useCallback((level: number) => {
      remote.current = level;
    }, []),
  );

  useEffect(() => {
    let raf = 0;
    const tick = (t: number) => {
      const target =
        mode === "speaking" ? Math.min(1, remote.current * 3.5) : mode === "listening" ? Math.min(1, local.current * 4) : 0;
      smoothed.current += (target - smoothed.current) * 0.25;
      bars.current.forEach((bar, i) => {
        if (!bar) return;
        const wobble = 0.55 + 0.45 * Math.sin(t / 140 + i * 1.3);
        const idle = mode === "thinking" || mode === "connecting" ? 0.25 + 0.2 * Math.sin(t / 220 + i) : 0.18;
        bar.style.transform = `scaleY(${Math.max(idle, smoothed.current * wobble)})`;
      });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [mode]);

  return (
    <div
      className={cn(
        "grid shrink-0 place-items-center rounded-full border transition-colors duration-300",
        mode === "speaking" ? "border-brand-200 bg-brand-50" : "border-line bg-wash",
      )}
      style={{ width: size, height: size }}
      aria-hidden
    >
      <div className="flex items-center gap-[6%]" style={{ height: "40%" }}>
        {Array.from({ length: BARS }).map((_, i) => (
          <span
            key={i}
            ref={(el) => {
              bars.current[i] = el;
            }}
            className={cn(
              "h-full rounded-full transition-colors duration-300",
              mode === "speaking" ? "bg-brand-600" : mode === "listening" ? "bg-ink" : "bg-faint",
            )}
            style={{ width: Math.max(3, size * 0.055), transform: "scaleY(0.18)" }}
          />
        ))}
      </div>
    </div>
  );
}
