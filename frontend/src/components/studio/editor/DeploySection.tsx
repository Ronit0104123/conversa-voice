"use client";

import { Copy, Eye, Globe, History, Plus, RefreshCw, TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { api } from "@/lib/api";
import { withDefaults, type AgentConfig, type AgentVersion, type PromptPreview } from "@/lib/types";
import { cn } from "@/lib/utils";
import { formatDateTime, timeAgo } from "../format";
import { useStudio } from "../StudioShell";
import { buttonClass, ErrorNote, Field, IconButton, KeyValueEditor, Modal, Skeleton, TextInput, Toggle } from "../ui";
import { Panel, patchBlock, Section, type SectionProps } from "./shared";

const PHONE = /^\+?[0-9][0-9\s\-().]{6,}$/;
type PhoneSetup = { webhook: string | null; credentials: boolean; live: boolean };

function InboundSetup({ agentId, numbers, dirty }: { agentId: string; numbers: string[]; dirty: boolean }) {
  const { readOnly, handleError } = useStudio();
  const [setup, setSetup] = useState<PhoneSetup>();
  const [checks, setChecks] = useState<Record<string, string>>({});
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState("");

  useEffect(() => {
    if (readOnly) return;
    let active = true;
    api<PhoneSetup>("/api/twilio/setup")
      .then((data) => { if (active) setSetup(data); })
      .catch((e) => { if (active) setError(handleError(e)); });
    return () => { active = false; };
  }, [readOnly, handleError]);

  if (readOnly) return null;
  const check = async () => {
    setChecking(true);
    setError("");
    setChecks({});
    try {
      setChecks(await api<Record<string, string>>(`/api/twilio/check?agent_id=${encodeURIComponent(agentId)}`, { method: "POST" }));
    } catch (e) {
      setError(handleError(e));
    } finally {
      setChecking(false);
    }
  };
  const copy = async (label: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(label);
      setTimeout(() => setCopied(""), 1800);
    } catch {
      setError("Clipboard unavailable. Select the text to copy it manually.");
    }
  };

  return (
    <div className="space-y-3 border-t border-line-2 pt-3 text-[13px] text-ink-2">
      {setup && (
        <>
          {setup.webhook ? (
            <>
              <p>In Twilio, open each number’s Voice settings. Set “A call comes in” to Webhook, choose HTTP POST and save this URL.</p>
              <div className="flex items-center gap-2 rounded-lg bg-wash p-2">
                <code className="min-w-0 flex-1 break-all">{setup.webhook}</code>
                <button type="button" className={buttonClass.ghost} onClick={() => copy("url", setup.webhook!)}>
                  <Copy size={14} /> {copied === "url" ? "Copied" : "Copy URL"}
                </button>
              </div>
            </>
          ) : <p>Set TWILIO_PUBLIC_HOST to the public backend hostname to generate the webhook URL.</p>}
          {!setup.credentials && <p>Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN on the backend. A verified caller ID alone cannot receive calls here.</p>}
          {!setup.live && <p>Voice services are in mock mode. Connect all three live providers before sharing a number.</p>}
          {dirty ? <p>Save the agent to check and share its numbers.</p> : numbers.length > 0 && (
            <>
              <p>Agent <code>{agentId}</code> · Hinglish (Hindi and English)</p>
              {setup.credentials && setup.webhook && (
                <button type="button" className={buttonClass.secondary} disabled={checking} onClick={check}>
                  {checking ? "Checking…" : "Check Twilio settings"}
                </button>
              )}
              {numbers.map((number) => (
                <div key={number} className="flex flex-wrap items-center gap-2">
                  <code>{number}</code>
                  <button type="button" className={buttonClass.ghost} onClick={() => copy(number, number)}>
                    <Copy size={14} /> {copied === number ? "Copied" : "Copy number"}
                  </button>
                  <span>{checks[number]}</span>
                </div>
              ))}
              <p className="text-muted">Place a test call before sharing. The settings check doesn’t test audio. Copy the saved system prompt under Rendered prompt if needed.</p>
            </>
          )}
        </>
      )}
      {error && <ErrorNote>{error}</ErrorNote>}
    </div>
  );
}


function PhoneNumbers({ value, onChange }: { value: string[]; onChange: (value: string[]) => void }) {
  return (
    <div className="space-y-2">
      {value.map((n, i) => (
        <div key={i}>
          <div className="flex items-center gap-2">
            <TextInput
              aria-label={`Phone number ${i + 1}`}
              type="tel"
              value={n}
              placeholder="+14155550123"
              onChange={(e) => onChange(value.map((x, j) => (j === i ? e.target.value : x)))}
              className={cn("font-mono text-[13px]", n.trim() && !PHONE.test(n.trim()) && "border-coral-500/50")}
            />
            <IconButton label={`Remove ${n || "number"}`} onClick={() => onChange(value.filter((_, j) => j !== i))}>
              <X size={15} />
            </IconButton>
          </div>
          {n.trim() && !PHONE.test(n.trim()) ? <p className="mt-1 text-[12px] text-coral-500">Use international format, e.g. +14155550123.</p> : null}
        </div>
      ))}
      <button
        type="button"
        onClick={() => onChange([...value, ""])}
        className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[13px] font-medium text-ink-2 hover:bg-wash"
      >
        <Plus size={14} /> Add number
      </button>
    </div>
  );
}

function PromptPreviewPanel({ agentId, version, dirty }: { agentId: string; version: number; dirty: boolean }) {
  const { handleError } = useStudio();
  const [preview, setPreview] = useState<PromptPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    api<PromptPreview>(`/api/agents/${encodeURIComponent(agentId)}/prompt`)
      .then((p) => {
        setPreview(p);
        setError(null);
      })
      .catch((e) => setError(handleError(e)))
      .finally(() => setLoading(false));
  }, [agentId, handleError]);

  // Re-render after every save (the endpoint renders the saved version).
  useEffect(() => {
    const id = setTimeout(load, 0);
    return () => clearTimeout(id);
  }, [load, version]);

  const copy = async () => {
    if (!preview) return;
    try {
      await navigator.clipboard.writeText(preview.system_prompt);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {}
  };

  return (
    <Panel
      title="Rendered prompt"
      aside={
        <div className="flex items-center gap-1">
          <button type="button" onClick={copy} disabled={!preview} className={cn(buttonClass.ghost, "h-7 px-2 text-[12.5px]")}>
            <Copy size={13} /> {copied ? "Copied" : "Copy"}
          </button>
          <button type="button" onClick={load} disabled={loading} className={cn(buttonClass.ghost, "h-7 px-2 text-[12.5px]")}>
            <RefreshCw size={13} className={cn(loading && "animate-spin")} /> Refresh
          </button>
        </div>
      }
    >
      <p className="text-[12.5px] text-muted">
        Exactly what the LLM receives at the start of a call, with variables, speech rules, the date calendar, knowledge and tool notes filled in.
        {dirty ? <span className="font-medium text-ink-2"> Shows the saved version; save to include your changes.</span> : null}
      </p>
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {preview ? (
        <>
          <div>
            <p className="mb-1 text-[12px] font-medium text-faint">First message</p>
            <p className="rounded-lg bg-wash px-3 py-2 text-[13.5px] text-ink">{preview.first_message || <span className="text-faint">(caller speaks first)</span>}</p>
          </div>
          <div>
            <p className="mb-1 text-[12px] font-medium text-faint">System prompt</p>
            <pre className="scrollbar-thin max-h-[420px] overflow-auto rounded-lg border border-line-2 bg-wash p-3 font-mono text-[12px] leading-[1.6] whitespace-pre-wrap text-ink-2">
              {preview.system_prompt}
            </pre>
          </div>
          {preview.variables.length ? (
            <p className="text-[12.5px] text-muted">
              Variables: <span className="font-mono text-ink-2">{preview.variables.join(", ")}</span>
            </p>
          ) : null}
        </>
      ) : !error ? (
        <Skeleton className="h-40" />
      ) : null}
    </Panel>
  );
}

function VersionHistory({
  agentId,
  version,
  onLoad,
}: {
  agentId: string;
  version: number;
  onLoad: (config: AgentConfig, version: number) => void;
}) {
  const { handleError } = useStudio();
  const [versions, setVersions] = useState<AgentVersion[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [viewing, setViewing] = useState<{ version: number; config: AgentConfig | null } | null>(null);

  useEffect(() => {
    let alive = true;
    api<{ versions: AgentVersion[] }>(`/api/agents/${encodeURIComponent(agentId)}/versions`)
      .then((r) => alive && setVersions(r.versions))
      .catch((e) => alive && setError(handleError(e)));
    return () => {
      alive = false;
    };
  }, [agentId, version, handleError]);

  const view = (v: number) => {
    setViewing({ version: v, config: null });
    api<{ version: number; config: AgentConfig }>(`/api/agents/${encodeURIComponent(agentId)}/versions/${v}`)
      .then((r) => setViewing({ version: v, config: r.config }))
      .catch((e) => {
        setError(handleError(e));
        setViewing(null);
      });
  };

  return (
    <Panel title={<span className="inline-flex items-center gap-1.5"><History size={14} /> Version history</span>}>
      <p className="text-[12.5px] text-muted">Every save creates a version. Calls record the version they ran on.</p>
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {versions === null && !error ? <Skeleton className="h-24" /> : null}
      {versions && versions.length === 0 ? <p className="text-[13px] text-faint">No versions recorded yet.</p> : null}
      {versions && versions.length ? (
        <ul className="scrollbar-thin max-h-[280px] divide-y divide-line-2 overflow-y-auto rounded-lg border border-line-2">
          {versions.map((v) => (
            <li key={v.version} className="flex items-center gap-3 px-3 py-2">
              <span className="w-10 font-mono text-[13px] font-medium text-ink">v{v.version}</span>
              <span className="min-w-0 flex-1 truncate text-[12.5px] text-muted" title={formatDateTime(v.created_at)}>
                {timeAgo(v.created_at)}
                {v.version === version ? <span className="ml-2 font-medium text-brand-700">current</span> : null}
              </span>
              <button type="button" onClick={() => view(v.version)} className={cn(buttonClass.ghost, "h-7 px-2 text-[12.5px]")}>
                <Eye size={13} /> View
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      <Modal
        open={viewing !== null}
        onClose={() => setViewing(null)}
        wide
        title={viewing ? `Version ${viewing.version}` : ""}
        description="Read-only. Load it into the editor to review or restore it; nothing changes until you save."
        footer={
          <>
            <button type="button" className={buttonClass.secondary} onClick={() => setViewing(null)}>
              Close
            </button>
            <button
              type="button"
              className={buttonClass.primary}
              disabled={!viewing?.config || viewing.version === version}
              onClick={() => {
                if (viewing?.config) onLoad(withDefaults(viewing.config), viewing.version);
                setViewing(null);
              }}
            >
              Load into editor
            </button>
          </>
        }
      >
        {viewing?.config ? (
          <pre className="scrollbar-thin overflow-auto rounded-lg border border-line-2 bg-wash p-3 font-mono text-[12px] leading-[1.55] text-ink-2">
            {JSON.stringify(viewing.config, null, 2)}
          </pre>
        ) : (
          <Skeleton className="h-64" />
        )}
      </Modal>
    </Panel>
  );
}

/** Section 6: post-call webhook, phone numbers, public access, prompt preview and versions. */
export function DeploySection({
  config,
  update,
  agentId,
  version,
  isPublic,
  phoneNumbers,
  dirty,
  onIsPublic,
  onPhoneNumbers,
  onLoadVersion,
}: SectionProps & {
  agentId: string;
  version: number;
  isPublic: boolean;
  phoneNumbers: string[];
  dirty: boolean;
  onIsPublic: (value: boolean) => void;
  onPhoneNumbers: (value: string[]) => void;
  onLoadVersion: (config: AgentConfig, version: number) => void;
}) {
  const uid = useId();
  const url = config.webhooks.post_call_url.trim();
  return (
    <Section id="deploy" title="Webhooks & deploy" description="Where call reports go, which numbers reach this agent, and who can call it.">
      <Panel title="Post-call webhook">
        <Field
          label="URL"
          htmlFor={`${uid}-hook`}
          hint='After every call, receives {"event": "call.ended", call, transcript, stages, metrics, usage, variables}.'
          error={url && !/^https?:\/\/\S+$/.test(url) ? "Enter a full http:// or https:// URL." : null}
        >
          <TextInput
            id={`${uid}-hook`}
            type="url"
            value={config.webhooks.post_call_url}
            placeholder="https://example.com/webhooks/conversa"
            onChange={(e) => patchBlock(update, "webhooks", { post_call_url: e.target.value })}
            className="font-mono text-[13px]"
          />
        </Field>
        <Field label="Headers">
          <KeyValueEditor
            label="Webhook headers"
            value={config.webhooks.headers}
            onChange={(headers) => patchBlock(update, "webhooks", { headers })}
            keyPlaceholder="Authorization"
            valuePlaceholder="Bearer …"
            addLabel="Add header"
          />
        </Field>
      </Panel>

      <Panel title="Phone numbers">
        <p className="text-[12.5px] text-muted">Add a Twilio voice number you own, including its country code. Saving assigns it to this agent even when web access is private.</p>
        <PhoneNumbers value={phoneNumbers} onChange={onPhoneNumbers} />
        <InboundSetup key={JSON.stringify([agentId, dirty])} agentId={agentId} numbers={phoneNumbers} dirty={dirty} />
      </Panel>

      <Panel title={<span className="inline-flex items-center gap-1.5"><Globe size={14} /> Web access</span>}>
        <Toggle
          checked={isPublic}
          onChange={onIsPublic}
          label="Public agent"
          description="Anyone with the site can start a web call with this agent, without the admin token."
        />
        {isPublic ? (
          <p className="flex items-start gap-2 rounded-lg border border-amber-500/25 bg-amber-500/10 px-3 py-2 text-[12.5px] leading-snug text-ink-2">
            <TriangleAlert size={14} className="mt-px shrink-0 text-amber-500" />
            Public calls use your provider keys and count toward your bills. Only make agents public that are meant for anonymous visitors.
          </p>
        ) : null}
      </Panel>

      <PromptPreviewPanel agentId={agentId} version={version} dirty={dirty} />
      <VersionHistory agentId={agentId} version={version} onLoad={onLoadVersion} />
    </Section>
  );
}
