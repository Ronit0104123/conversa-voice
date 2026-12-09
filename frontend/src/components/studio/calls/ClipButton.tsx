"use client";

import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { useAudioUrl } from "../audio";

export type ClipChannel = "caller" | "agent" | "both";

/** Plays one span of a call recording, loaded on first click. */
export function ClipButton({
  callId,
  start,
  end,
  channel = "both",
  label,
  title,
}: {
  callId: string;
  start: number;
  end: number;
  channel?: ClipChannel;
  label?: string;
  title?: string;
}) {
  const [active, setActive] = useState(false);
  const [playing, setPlaying] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);
  const from = Math.max(0, start);
  const to = Math.min(Math.max(end, from + 0.1), from + 60);
  const path = active
    ? `/api/calls/${encodeURIComponent(callId)}/clip?start=${from.toFixed(2)}&end=${to.toFixed(2)}&channel=${channel}`
    : null;
  const { url, error } = useAudioUrl(path);

  useEffect(() => {
    if (!url) return;
    const el = new Audio(url);
    audio.current = el;
    el.onended = () => setPlaying(false);
    void el.play().then(() => setPlaying(true)).catch(() => setPlaying(false));
    return () => {
      el.pause();
      audio.current = null;
    };
  }, [url]);

  const toggle = () => {
    if (!active) return setActive(true);
    const el = audio.current;
    if (!el) return;
    if (el.paused) void el.play().then(() => setPlaying(true));
    else {
      el.pause();
      setPlaying(false);
    }
  };

  const icon = playing ? <Pause size={12} /> : <Play size={12} />;
  return (
    <button
      type="button"
      onClick={toggle}
      title={error ?? title ?? "Play this turn (caller and agent)"}
      className={cn(
        "inline-flex h-7 shrink-0 items-center justify-center gap-1.5 rounded-md border border-line text-ink-2 hover:bg-wash",
        label ? "px-2 text-[12px]" : "w-7",
        error && "text-coral-500",
      )}
    >
      {icon}
      {label ? <span>{label}</span> : null}
    </button>
  );
}
