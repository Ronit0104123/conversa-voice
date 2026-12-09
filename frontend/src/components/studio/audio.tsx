"use client";

import { forwardRef, useEffect, useState } from "react";
import { errorMessage, fetchBlob } from "@/lib/api";

/** An object URL for an authenticated audio endpoint (an <audio src> can't
 * send the admin token), released when the path changes or on unmount. */
export function useAudioUrl(path: string | null): { url: string | null; error: string | null } {
  const [state, setState] = useState<{ path: string | null; url: string | null; error: string | null }>({ path: null, url: null, error: null });

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let url: string | null = null;
    fetchBlob(path, controller.signal)
      .then((blob) => {
        url = URL.createObjectURL(blob);
        setState({ path, url, error: null });
      })
      .catch((e) => {
        if (!controller.signal.aborted) setState({ path, url: null, error: errorMessage(e) });
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [path]);

  return state.path === path ? { url: state.url, error: state.error } : { url: null, error: null };
}

/** A plain audio player for an authenticated endpoint. */
export const AuthedAudio = forwardRef<HTMLAudioElement, { path: string; className?: string }>(function AuthedAudio({ path, className }, ref) {
  const { url, error } = useAudioUrl(path);
  if (error) return <p className="text-[12.5px] text-coral-500">Couldn&apos;t load the audio: {error}</p>;
  if (!url) return <div className="h-10 animate-pulse rounded-lg bg-line-2" aria-label="Loading audio" />;
  return <audio ref={ref} controls preload="metadata" src={url} className={className ?? "h-10 w-full"} />;
});
