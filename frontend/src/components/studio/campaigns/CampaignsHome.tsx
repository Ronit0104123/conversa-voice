"use client";

import { Megaphone, Plus, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Campaign } from "@/lib/types";
import { cn } from "@/lib/utils";
import { humanize, timeAgo } from "../format";
import { GuardedLink, useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, Skeleton } from "../ui";
import { NewCampaignDialog } from "./NewCampaignDialog";
import { ProgressBar } from "./ProgressBar";
import { CAMPAIGN_TONE, doneCount } from "./status";
import { TelephonyNotice } from "./TelephonyNotice";

const COLUMNS = "md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_minmax(0,1.2fr)_88px]";

function CampaignRow({ campaign }: { campaign: Campaign }) {
  const { total, statuses } = campaign.stats;
  const done = doneCount(statuses);
  return (
    <li>
      <GuardedLink
        href={`/studio/campaigns/${encodeURIComponent(campaign.id)}`}
        className={cn("grid grid-cols-1 gap-x-6 gap-y-2 px-4 py-3.5 transition-colors hover:bg-wash sm:px-5 md:items-center", COLUMNS)}
      >
        <div className="flex min-w-0 items-center gap-2">
          <p className="truncate text-[14.5px] font-semibold text-ink">{campaign.name}</p>
          <Badge tone={CAMPAIGN_TONE[campaign.status]}>{humanize(campaign.status)}</Badge>
        </div>
        <p className="truncate text-[13px] text-muted">{campaign.agent_name ?? "Deleted agent"}</p>
        <div className="min-w-0">
          <ProgressBar statuses={statuses} total={total} />
          <p className="mt-1 text-[12px] text-muted">
            <span className="font-mono text-ink-2">{done}</span> of <span className="font-mono text-ink-2">{total}</span> contacts done
          </p>
        </div>
        <span className="text-[12.5px] text-muted md:text-right">{timeAgo(campaign.updated_at)}</span>
      </GuardedLink>
    </li>
  );
}

/** Every outbound campaign with its progress. */
export function CampaignsHome() {
  const { handleError, readOnly } = useStudio();
  const [campaigns, setCampaigns] = useState<Campaign[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    setRefreshing(true);
    try {
      const r = await api<{ campaigns: Campaign[] }>("/api/campaigns");
      setCampaigns(r.campaigns);
      setError(null);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setRefreshing(false);
    }
  }, [handleError]);

  useEffect(() => {
    const id = setTimeout(load, 0);
    return () => clearTimeout(id);
  }, [load]);

  return (
    <main className="mx-auto max-w-[1200px] px-4 py-8 sm:px-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[24px] font-semibold tracking-[-0.02em] text-ink">Campaigns</h1>
          <p className="mt-1 text-[14px] text-muted">Upload a contact list and let an agent call through it, inside your calling hours.</p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={load} className={buttonClass.secondary} aria-label="Refresh" disabled={refreshing}>
            <RefreshCw size={14} className={cn(refreshing && "animate-spin")} />
          </button>
          <button
            type="button"
            onClick={() => setCreating(true)}
            className={buttonClass.primary}
            disabled={readOnly}
            title={readOnly ? "Sign in to create campaigns" : undefined}
          >
            <Plus size={15} /> New campaign
          </button>
        </div>
      </div>

      <TelephonyNotice className="mt-6" />
      {error ? <ErrorNote className="mt-6">{error}</ErrorNote> : null}

      <section aria-label="Campaigns" className="mt-6 overflow-hidden rounded-xl border border-line bg-white">
        <div className={cn("hidden gap-x-6 border-b border-line-2 px-5 py-2.5 text-[12px] font-medium text-faint md:grid", COLUMNS)}>
          <span>Campaign</span>
          <span>Agent</span>
          <span>Progress</span>
          <span className="text-right">Updated</span>
        </div>
        {campaigns === null ? (
          <div className="space-y-3 p-5">
            {Array.from({ length: 3 }).map((_, i) => (
              <Skeleton key={i} className="h-12" />
            ))}
          </div>
        ) : campaigns.length === 0 ? (
          <div className="px-6 py-16 text-center">
            <span className="mx-auto grid h-10 w-10 place-items-center rounded-xl border border-line bg-wash text-muted">
              <Megaphone size={18} />
            </span>
            <p className="mt-4 text-[15px] font-semibold text-ink">No campaigns yet</p>
            <p className="mt-1 text-[14px] text-muted">Pick an agent, upload a CSV of numbers, and start calling.</p>
            <button type="button" onClick={() => setCreating(true)} className={cn(buttonClass.primary, "mt-5")} disabled={readOnly}>
              <Plus size={15} /> New campaign
            </button>
          </div>
        ) : (
          <ul className="divide-y divide-line-2">
            {campaigns.map((c) => (
              <CampaignRow key={c.id} campaign={c} />
            ))}
          </ul>
        )}
      </section>

      <NewCampaignDialog open={creating} onClose={() => setCreating(false)} />
    </main>
  );
}
