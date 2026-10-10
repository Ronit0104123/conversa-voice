"use client";

import { useEffect, useState } from "react";
import type { Catalog, Template } from "@/lib/types";
import { API_URL } from "@/lib/utils";

/** Median per-stage latency over recent calls, measured by the backend. */
export type Latency = {
  calls: number;
  median_ms: Record<string, number>;
  /** The latest finished voice call: per-turn response times and stage medians (no transcript). */
  latest_call: {
    turns_ms: number[];
    stages_ms: Record<string, number>;
    outcome: string | null;
    duration_secs: number | null;
    started_at: string | null;
  } | null;
};

// One request per resource per page load, shared by every section that needs it.
const cache = new Map<string, Promise<unknown>>();

function load<T>(path: string): Promise<T> {
  if (!cache.has(path)) {
    const p = fetch(`${API_URL}${path}`).then((r) => {
      if (!r.ok) throw new Error(`${path} → ${r.status}`);
      return r.json();
    });
    p.catch(() => cache.delete(path)); // allow a retry on the next mount
    cache.set(path, p);
  }
  return cache.get(path) as Promise<T>;
}

function usePublic<T>(path: string): { data: T | null; error: boolean } {
  const [state, setState] = useState<{ data: T | null; error: boolean }>({ data: null, error: false });
  useEffect(() => {
    let alive = true;
    load<T>(path).then(
      (data) => alive && setState({ data, error: false }),
      () => alive && setState({ data: null, error: true }),
    );
    return () => {
      alive = false;
    };
  }, [path]);
  return state;
}

export const useCatalog = () => usePublic<Catalog>("/api/public/catalog");
export const useTemplates = () => usePublic<{ templates: Template[] }>("/api/public/templates");
export const useLatency = () => usePublic<Latency>("/api/public/latency");
