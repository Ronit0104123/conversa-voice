"use client";

import { ArrowLeft, Download, LoaderCircle, Pause, Play, Square, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, downloadFile } from "@/lib/api";
import type { AgentDetail, Campaign, CampaignSettings, TelephonyStatus } from "@/lib/types";
import { cn } from "@/lib/utils";
import { StatTile } from "../AgentsHome";
import { formatDateTime, humanize } from "../format";
import { GuardedLink, useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, Modal, Skeleton } from "../ui";
import { ContactsTable } from "./ContactsTable";
import { ContactsUpload } from "./ContactsUpload";
import { ProgressBar } from "./ProgressBar";
import { SettingsForm } from "./SettingsForm";
import { CAMPAIGN_TONE, doneCount, windowLabel } from "./status";
import { TelephonyNotice } from "./TelephonyNotice";

const POLL_MS = 5000;

type Action = "start" | "pause" | "cancel";

function Panel({ title, description, children }: { title: string; description?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-line bg-white p-4 sm:p-5">
      <h2 className="text-[14px] font-semibold text-ink">{title}</h2>
      {description ? <p className="mt-0.5 text-[13px] text-muted">{description}</p> : null}
      <div className="mt-4">{children}</div>
    </section>
  );
}

function Outcomes({ outcomes }: { outcomes: Record<string, number> }) {
  const entries = Object.entries(outcomes).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return <p className="text-[13px] text-muted">Results show up here as calls finish.</p>;
  const max = entries[0][1];
  return (
    <ul className="space-y-2">
      {entries.map(([outcome, n]) => (
        <li key={outcome} className="grid grid-cols-[minmax(0,140px)_minmax(0,1fr)_40px] items-center gap-3 text-[13px]">
          <span className="truncate text-ink-2">{humanize(outcome)}</span>
          <span className="h-1.5 overflow-hidden rounded-full bg-line-2">
            <span className="block h-full rounded-full bg-brand-500" style={{ width: `${(n / max) * 100}%` }} />
          </span>
          <span className="text-right font-mono text-ink">{n}</span>
        </li>
      ))}
    </ul>
  );
}

/** One campaign: progress, controls, settings and contacts. Polls while it's running. */
export function CampaignDetail({ campaignId }: { campaignId: string }) {
  const { handleError, readOnly, navigate } = useStudio();
  const [campaign, setCampaign] = useState<Campaign | null>(null);
  const [agentVariables, setAgentVariables] = useState<string[]>([]);
  const [defaultFrom, setDefaultFrom] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<Action | "delete" | "clear" | null>(null);
  const [confirm, setConfirm] = useState<"cancel" | "delete" | "clear" | null>(null);
  const [contactsVersion, setContactsVersion] = useState(0);
  const path = `/api/campaigns/${encodeURIComponent(campaignId)}`;

  const load = useCallback(async () => {
    try {
      setCampaign(await api<Campaign>(path));
      setError(null);
    } catch (e) {
      setError(handleError(e));
    }
  }, [path, handleError]);

  useEffect(() => {
    const id = setTimeout(load, 0);
    api<TelephonyStatus>("/api/campaigns/telephony")
      .then((s) => setDefaultFrom(s.default_from_number))
      .catch(() => undefined);
    return () => clearTimeout(id);
  }, [load]);

  const agentId = campaign?.agent_id;
  useEffect(() => {
    if (!agentId) return;
    let alive = true;
    api<AgentDetail>(`/api/agents/${encodeURIComponent(agentId)}`)
      .then((a) => alive && setAgentVariables(Object.keys(a.config.variables)))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [agentId]);

  const running = campaign?.status === "running";
  // A paused campaign can still have calls finishing.
  const live = running || !!(campaign?.stats.statuses.dialing || campaign?.stats.statuses.in_call);
  useEffect(() => {
    if (!live) return;
    const id = setInterval(() => {
      load();
      setContactsVersion((v) => v + 1);
    }, POLL_MS);
    return () => clearInterval(id);
  }, [live, load]);

  const run = async (action: Action) => {
    setBusy(action);
    setConfirm(null);
    try {
      setCampaign(await api<Campaign>(`${path}/${action}`, { method: "POST" }));
      setContactsVersion((v) => v + 1);
      setError(null);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    setBusy("delete");
    try {
      await api(path, { method: "DELETE" });
      navigate("/studio/campaigns");
    } catch (e) {
      setError(handleError(e));
      setBusy(null);
      setConfirm(null);
    }
  };

  const clearContacts = async () => {
    setBusy("clear");
    setConfirm(null);
    try {
      await api(`${path}/contacts`, { method: "DELETE" });
      await load();
      setContactsVersion((v) => v + 1);
    } catch (e) {
      setError(handleError(e));
    } finally {
      setBusy(null);
    }
  };

  const saveSettings = async (settings: CampaignSettings) => {
    try {
      setCampaign(await api<Campaign>(path, { method: "PUT", body: { settings } }));
      setError(null);
    } catch (e) {
      setError(handleError(e));
    }
  };

  const exportResults = async () => {
    try {
      await downloadFile(`${path}/export`, "campaign-results.csv");
    } catch (e) {
      setError(handleError(e));
    }
  };

  if (!campaign) {
    return (
      <main className="mx-auto max-w-[1200px] px-4 py-8 sm:px-6">
        {error ? <ErrorNote>{error}</ErrorNote> : <Skeleton className="h-40 rounded-xl" />}
      </main>
    );
  }

  const { status, stats } = campaign;
  const editable = !readOnly && (status === "draft" || status === "paused");
  const finished = status === "completed" || status === "cancelled";
  const queued = stats.statuses.queued ?? 0;
  const spinner = (a: typeof busy) => (busy === a ? <LoaderCircle size={14} className="animate-spin" /> : null);

  return (
    <main className="mx-auto max-w-[1200px] px-4 py-8 sm:px-6">
      <GuardedLink href="/studio/campaigns" className="inline-flex items-center gap-1.5 text-[13px] text-muted hover:text-ink">
        <ArrowLeft size={14} /> Campaigns
      </GuardedLink>

      <div className="mt-3 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2.5">
            <h1 className="truncate text-[24px] font-semibold tracking-[-0.02em] text-ink">{campaign.name}</h1>
            <Badge tone={CAMPAIGN_TONE[status]}>
              {running ? <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-brand-500" /> : null}
              {humanize(status)}
            </Badge>
          </div>
          <p className="mt-1 text-[13.5px] text-muted">
            {campaign.agent_name ? (
              <GuardedLink href={`/studio/agents/${encodeURIComponent(campaign.agent_id)}`} className="text-ink-2 hover:underline">
                {campaign.agent_name}
              </GuardedLink>
            ) : (
              "Deleted agent"
            )}{" "}
            · {windowLabel(campaign.settings.window)}
          </p>
        </div>
        {!readOnly ? (
          <div className="flex flex-wrap items-center gap-2">
            {status === "draft" || status === "paused" ? (
              <button
                type="button"
                className={buttonClass.primary}
                onClick={() => run("start")}
                disabled={!!busy || !queued}
                title={queued ? undefined : "Upload contacts first"}
              >
                {spinner("start") ?? <Play size={14} />} {status === "paused" ? "Resume" : "Start"}
              </button>
            ) : null}
            {running ? (
              <button type="button" className={buttonClass.secondary} onClick={() => run("pause")} disabled={!!busy}>
                {spinner("pause") ?? <Pause size={14} />} Pause
              </button>
            ) : null}
            {!finished && status !== "draft" ? (
              <button type="button" className={buttonClass.secondary} onClick={() => setConfirm("cancel")} disabled={!!busy}>
                {spinner("cancel") ?? <Square size={13} />} Cancel
              </button>
            ) : null}
            <button type="button" className={buttonClass.secondary} onClick={exportResults} disabled={!stats.total}>
              <Download size={14} /> Export
            </button>
            {!running ? (
              <button type="button" className={buttonClass.ghost} onClick={() => setConfirm("delete")} disabled={!!busy} aria-label="Delete campaign">
                <Trash2 size={14} />
              </button>
            ) : null}
          </div>
        ) : null}
      </div>

      {!finished ? <TelephonyNotice className="mt-5" /> : null}
      {error ? <ErrorNote className="mt-5">{error}</ErrorNote> : null}

      <section aria-label="Progress" className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile label="Contacts" value={String(stats.total)} hint={`${queued} waiting`} />
        <StatTile
          label="Done"
          value={String(doneCount(stats.statuses))}
          hint={stats.total ? `${Math.round((doneCount(stats.statuses) / stats.total) * 100)}%` : undefined}
        />
        <StatTile label="On a call now" value={String((stats.statuses.dialing ?? 0) + (stats.statuses.in_call ?? 0))} />
        <StatTile
          label="Unreachable"
          value={String(stats.statuses.failed ?? 0)}
          hint={campaign.started_at ? `Started ${formatDateTime(campaign.started_at)}` : "Not started"}
        />
      </section>
      <ProgressBar statuses={stats.statuses} total={stats.total} className="mt-3 h-2" />

      <div className="mt-6 grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <Panel title="Results" description="The agent's headline result for each finished call.">
          <Outcomes outcomes={stats.outcomes} />
        </Panel>
        <Panel
          title="Settings"
          description={editable ? "Changes apply to calls placed after you save." : status === "running" ? "Pause the campaign to change these." : undefined}
        >
          <SettingsForm settings={campaign.settings} editable={editable} defaultFromNumber={defaultFrom} onSave={saveSettings} />
        </Panel>
      </div>

      {editable ? (
        <div className="mt-4">
          <Panel title="Add contacts" description="One row per person. Every other column becomes a variable the agent can use.">
            <ContactsUpload
              campaignId={campaign.id}
              agentVariables={agentVariables}
              onImported={() => {
                load();
                setContactsVersion((v) => v + 1);
              }}
            />
            {status === "draft" && stats.total ? (
              <button
                type="button"
                className={cn(buttonClass.ghost, "mt-3 h-8 px-2 text-[12.5px] text-muted")}
                onClick={() => setConfirm("clear")}
                disabled={!!busy}
              >
                {spinner("clear")} Remove queued contacts
              </button>
            ) : null}
          </Panel>
        </div>
      ) : null}

      <div className="mt-4">
        <ContactsTable campaignId={campaign.id} version={contactsVersion} />
      </div>

      <Modal
        open={confirm !== null}
        onClose={() => setConfirm(null)}
        title={confirm === "delete" ? "Delete this campaign?" : confirm === "clear" ? "Remove queued contacts?" : "Cancel this campaign?"}
        description={
          confirm === "delete"
            ? "Its contacts and results are deleted. Call logs stay."
            : confirm === "clear"
              ? "Contacts that haven't been called yet are removed."
              : "Calls in progress finish; nobody else is called. This can't be undone."
        }
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setConfirm(null)}>
              Keep it
            </button>
            <button
              type="button"
              className={buttonClass.danger}
              onClick={() => (confirm === "delete" ? remove() : confirm === "clear" ? clearContacts() : run("cancel"))}
              disabled={!!busy}
            >
              {confirm === "delete" ? "Delete" : confirm === "clear" ? "Remove" : "Cancel campaign"}
            </button>
          </>
        }
      />
    </main>
  );
}
