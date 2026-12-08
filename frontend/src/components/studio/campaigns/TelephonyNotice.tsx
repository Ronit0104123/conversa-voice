"use client";

import { TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { TelephonyStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Warns when the server can't place calls yet. Silent when it can, or when the check fails. */
export function TelephonyNotice({ className }: { className?: string }) {
  const [status, setStatus] = useState<TelephonyStatus | null>(null);

  useEffect(() => {
    let alive = true;
    api<TelephonyStatus>("/api/campaigns/telephony")
      .then((s) => alive && setStatus(s))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  if (!status || status.configured) return null;
  return (
    <div className={cn("flex gap-2.5 rounded-lg border border-amber-500/25 bg-amber-500/[0.07] px-3.5 py-3 text-[13px] text-ink-2", className)}>
      <TriangleAlert size={15} className="mt-0.5 shrink-0 text-amber-500" />
      <p>
        Campaigns can be set up, but calls won&apos;t go out until the server has{" "}
        {status.missing.map((name, i) => (
          <span key={name}>
            {i ? ", " : ""}
            <code className="font-mono text-[12.5px]">{name}</code>
          </span>
        ))}{" "}
        set.
      </p>
    </div>
  );
}
