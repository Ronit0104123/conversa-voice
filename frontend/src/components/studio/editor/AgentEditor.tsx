"use client";

import { ArrowLeft, Check, Copy, Gauge, History, LoaderCircle, PhoneCall, Trash2, Undo2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, validationIssues, type ValidationIssue } from "@/lib/api";
import {
  templateVariables,
  withDefaults,
  BUILTIN_VARIABLES,
  type AgentConfig,
  type AgentDetail,
  type AgentDraft,
  type Catalog,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { AGENT_UPDATED_EVENT } from "../Copilot";
import { GuardedLink, useStudio } from "../StudioShell";
import { Badge, buttonClass, ErrorNote, Field, Skeleton, TextInput } from "../ui";
import { AgentSection } from "./AgentSection";
import { AnalysisSection } from "./AnalysisSection";
import { CallSection } from "./CallSection";
import { DeploySection } from "./DeploySection";
import { ModelsSection } from "./ModelsSection";
import { SECTIONS, sectionForPath, type ConfigUpdate, type SectionId } from "./shared";
import { TestCallPanel } from "./TestCallPanel";
import { ToolsSection } from "./ToolsSection";
import { TurnTakingSection } from "./TurnTakingSection";

function draftOf(agent: AgentDetail): AgentDraft {
  return {
    name: agent.name,
    description: agent.description ?? "",
    config: withDefaults(agent.config),
    is_public: agent.is_public,
    phone_numbers: [...(agent.phone_numbers ?? [])],
  };
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

function scrollToSection(id: SectionId) {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/** Highlights the section currently in view. */
function useActiveSection(enabled: boolean): SectionId {
  const [active, setActive] = useState<SectionId>("agent");
  useEffect(() => {
    if (!enabled) return;
    const visible = new Map<string, number>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) visible.set(e.target.id, e.isIntersecting ? e.intersectionRatio : 0);
        const best = SECTIONS.find((s) => (visible.get(s.id) ?? 0) > 0);
        if (best) setActive(best.id);
      },
      { rootMargin: "-130px 0px -55% 0px", threshold: [0, 0.01, 0.25] },
    );
    for (const s of SECTIONS) {
      const el = document.getElementById(s.id);
      if (el) observer.observe(el);
    }
    return () => observer.disconnect();
  }, [enabled]);
  return active;
}

type SaveError = { message: string; issues: ValidationIssue[] };

/** /studio/agents/[id]: edit every part of an agent's config, test-call it, save versions. */
export function AgentEditor({ agentId }: { agentId: string }) {
  const { handleError, setLeaveGuard, navigate, readOnly } = useStudio();
  const [agent, setAgent] = useState<AgentDetail | null>(null);
  const [draft, setDraft] = useState<AgentDraft | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<{ notFound: boolean; message: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<SaveError | null>(null);
  const [justSaved, setJustSaved] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState<"duplicate" | "delete" | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [loadedVersion, setLoadedVersion] = useState<number | null>(null);
  const [copilotChanged, setCopilotChanged] = useState(false);
  const path = `/api/agents/${encodeURIComponent(agentId)}`;

  // ── load ──────────────────────────────────────────────────────────────────
  useEffect(() => {
    let alive = true;
    api<AgentDetail>(path)
      .then((a) => {
        if (!alive) return;
        setAgent(a);
        setDraft(draftOf(a));
      })
      .catch((e) => {
        if (!alive) return;
        const message = handleError(e);
        setLoadError({ notFound: e instanceof ApiError && e.status === 404, message });
      });
    api<Catalog>("/api/catalog")
      .then((c) => alive && setCatalog(c))
      .catch((e) => alive && setCatalogError(handleError(e)));
    return () => {
      alive = false;
    };
  }, [path, handleError]);

  // The Copilot saved a new version of this agent: reload it, unless that would
  // throw away edits you haven't saved (then offer to reload instead).
  const reloadFromServer = useCallback(() => {
    api<AgentDetail>(path)
      .then((a) => {
        setAgent(a);
        setDraft(draftOf(a));
        setCopilotChanged(false);
      })
      .catch((e) => handleError(e));
  }, [path, handleError]);

  const saved = useMemo(() => (agent ? draftOf(agent) : null), [agent]);
  const dirty = useMemo(() => Boolean(draft && saved && !same(draft, saved)), [draft, saved]);

  // ── unsaved-changes guard (in-app links + tab close/reload) ────────────────
  const dirtyRef = useRef(false);
  useEffect(() => {
    dirtyRef.current = dirty;
  }, [dirty]);
  useEffect(() => {
    setLeaveGuard(() => dirtyRef.current);
    return () => setLeaveGuard(null);
  }, [setLeaveGuard]);
  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [dirty]);

  useEffect(() => {
    const onUpdated = (e: Event) => {
      if ((e as CustomEvent<{ agentId: string }>).detail?.agentId !== agentId) return;
      if (dirtyRef.current) setCopilotChanged(true);
      else reloadFromServer();
    };
    window.addEventListener(AGENT_UPDATED_EVENT, onUpdated);
    return () => window.removeEventListener(AGENT_UPDATED_EVENT, onUpdated);
  }, [agentId, reloadFromServer]);

  // ── edits ─────────────────────────────────────────────────────────────────
  const update: ConfigUpdate = useCallback((fn) => setDraft((d) => (d ? { ...d, config: fn(d.config) } : d)), []);
  const setField = <K extends keyof AgentDraft>(key: K, value: AgentDraft[K]) => setDraft((d) => (d ? { ...d, [key]: value } : d));

  const draftRef = useRef<AgentDraft | null>(null);
  const savedRef = useRef<AgentDraft | null>(null);
  useEffect(() => {
    draftRef.current = draft;
    savedRef.current = saved;
  }, [draft, saved]);

  const save = useCallback(async (): Promise<boolean> => {
    const sent = draftRef.current;
    if (!sent) return false;
    setSaving(true);
    setSaveError(null);
    try {
      // Only send the config when it changed: every config save creates a new version.
      const base = savedRef.current;
      const { config, ...rest } = sent;
      const body = {
        ...rest,
        phone_numbers: sent.phone_numbers.map((n) => n.trim()).filter(Boolean),
        ...(base && same(base.config, config) ? {} : { config }),
      };
      const res = await api<AgentDetail>(path, { method: "PUT", body });
      setAgent(res);
      // Keep edits made while the request was in flight.
      setDraft((cur) => (cur && !same(cur, sent) ? cur : draftOf(res)));
      setLoadedVersion(null);
      setJustSaved(true);
      setTimeout(() => setJustSaved(false), 1800);
      return true;
    } catch (e) {
      const message = handleError(e);
      const issues = e instanceof ApiError && e.status === 422 ? validationIssues(e.detail) : [];
      setSaveError({ message: issues.length ? "Fix these fields and save again:" : message, issues });
      return false;
    } finally {
      setSaving(false);
    }
  }, [path, handleError]);

  // Cmd/Ctrl+S saves.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (dirtyRef.current) void save();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save]);

  const discard = () => {
    if (saved) setDraft(saved);
    setLoadedVersion(null);
    setSaveError(null);
  };

  const duplicate = async () => {
    setBusy("duplicate");
    setActionError(null);
    try {
      const copy = await api<AgentDetail>(`${path}/duplicate`, { method: "POST" });
      navigate(`/studio/agents/${encodeURIComponent(copy.id)}`);
    } catch (e) {
      setActionError(handleError(e));
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    setBusy("delete");
    setActionError(null);
    try {
      await api<{ ok: boolean }>(path, { method: "DELETE" });
      setLeaveGuard(null);
      navigate("/studio");
    } catch (e) {
      setActionError(handleError(e));
      setConfirmDelete(false);
      setBusy(null);
    }
  };

  const loadVersion = (config: AgentConfig, version: number) => {
    update(() => config);
    setLoadedVersion(version);
    scrollToSection("agent");
  };

  const active = useActiveSection(Boolean(draft));

  // ── render ────────────────────────────────────────────────────────────────
  if (loadError) {
    return (
      <main className="mx-auto max-w-[640px] px-4 py-16 sm:px-6">
        <div className="rounded-2xl border border-line bg-white p-6 shadow-card">
          <p className="text-[15px] font-semibold text-ink">{loadError.notFound ? "Agent not found" : "Couldn't load this agent"}</p>
          <p className="mt-1 text-[14px] text-muted">
            {loadError.notFound ? "It may have been deleted." : loadError.message}
          </p>
          <GuardedLink href="/studio" className={cn(buttonClass.secondary, "mt-4")}>
            <ArrowLeft size={14} /> All agents
          </GuardedLink>
        </div>
      </main>
    );
  }

  if (!agent || !draft) {
    return (
      <main className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6" aria-busy="true">
        <Skeleton className="h-9 w-72" />
        <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
          <div className="space-y-4">
            <Skeleton className="h-80 rounded-xl" />
            <Skeleton className="h-64 rounded-xl" />
          </div>
          <Skeleton className="h-[520px] rounded-2xl" />
        </div>
      </main>
    );
  }

  const config = draft.config;
  const props = { config, update, catalog };
  const variableNames = templateVariables(`${config.system_prompt}\n${config.first_message}\n${config.knowledge}`).filter(
    (v) => !(BUILTIN_VARIABLES as readonly string[]).includes(v),
  );
  const isDemo = agent.id === "demo";

  return (
    <main>
      {/* Action bar */}
      <div className="sticky top-14 z-30 border-b border-line bg-white/95 backdrop-blur-xl">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5 sm:px-6">
          <GuardedLink href="/studio" className={cn(buttonClass.ghost, "h-8 w-8 px-0")} aria-current={undefined}>
            <ArrowLeft size={16} />
            <span className="sr-only">All agents</span>
          </GuardedLink>
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <label htmlFor="agent-display-name" className="sr-only">
              Agent name
            </label>
            <input
              id="agent-display-name"
              value={draft.name}
              onChange={(e) => setField("name", e.target.value)}
              maxLength={120}
              className="min-w-0 flex-1 truncate rounded-md border border-transparent bg-transparent px-1.5 py-1 text-[16px] font-semibold text-ink outline-none hover:border-line focus:border-ink/30 focus:bg-white sm:max-w-[360px]"
            />
            <Badge className="font-mono" title="Saved version">
              v{agent.version}
            </Badge>
            {dirty ? (
              <span className="inline-flex shrink-0 items-center gap-1.5 text-[12.5px] text-muted">
                <span className="h-1.5 w-1.5 rounded-full bg-amber-500" /> <span className="hidden sm:inline">Unsaved changes</span>
                <span className="sm:hidden">Unsaved</span>
              </span>
            ) : justSaved ? (
              <span className="inline-flex shrink-0 items-center gap-1 text-[12.5px] text-brand-700">
                <Check size={13} /> Saved
              </span>
            ) : null}
          </div>

          {confirmDelete ? (
            <div className="flex flex-wrap items-center gap-2" role="alertdialog" aria-label="Confirm delete">
              <span className="text-[13px] text-ink-2">Delete this agent and its versions? Calls are kept.</span>
              <button type="button" className={buttonClass.secondary} onClick={() => setConfirmDelete(false)} disabled={busy === "delete"} autoFocus>
                Cancel
              </button>
              <button type="button" className={buttonClass.danger} onClick={remove} disabled={busy === "delete"}>
                {busy === "delete" ? <LoaderCircle size={14} className="animate-spin" /> : <Trash2 size={14} />} Delete
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              <GuardedLink href={`/studio/calls?agent=${encodeURIComponent(agent.id)}`} className={buttonClass.ghost}>
                <PhoneCall size={14} /> <span className="hidden md:inline">Calls</span>
                <span className="font-mono text-[12px] text-faint">{agent.calls}</span>
              </GuardedLink>
              <GuardedLink href={`/studio/quality?agent=${encodeURIComponent(agent.id)}`} className={buttonClass.ghost}>
                <Gauge size={14} /> <span className="hidden md:inline">Quality</span>
              </GuardedLink>
              <button
                type="button"
                onClick={duplicate}
                disabled={busy !== null || readOnly}
                className={buttonClass.ghost}
                title={readOnly ? "Sign in to duplicate" : "Duplicate the saved version"}
              >
                {busy === "duplicate" ? <LoaderCircle size={14} className="animate-spin" /> : <Copy size={14} />}
                <span className="hidden md:inline">Duplicate</span>
              </button>
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                disabled={busy !== null || isDemo || readOnly}
                className={cn(buttonClass.ghost, "hover:text-coral-500")}
                title={readOnly ? "Sign in to delete" : isDemo ? "The demo agent can't be deleted" : "Delete agent"}
              >
                <Trash2 size={14} />
                <span className="hidden md:inline">Delete</span>
              </button>
              {dirty ? (
                <button type="button" onClick={discard} className={buttonClass.secondary} disabled={saving}>
                  <Undo2 size={14} /> <span className="hidden sm:inline">Discard</span>
                </button>
              ) : null}
              <button
                type="button"
                onClick={() => void save()}
                disabled={!dirty || saving || readOnly}
                className={buttonClass.primary}
                title={readOnly ? "Read-only demo: sign in to save" : "Save (⌘S)"}
              >
                {saving ? <LoaderCircle size={14} className="animate-spin" /> : null}
                Save
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="mx-auto grid max-w-[1440px] gap-6 px-4 py-6 sm:px-6 lg:grid-cols-[minmax(0,1fr)_340px] xl:grid-cols-[160px_minmax(0,1fr)_380px]">
        {/* Section nav (desktop) */}
        <nav aria-label="Editor sections" className="hidden xl:block">
          <ul className="sticky top-[136px] space-y-0.5">
            {SECTIONS.map((s) => (
              <li key={s.id}>
                <a
                  href={`#${s.id}`}
                  onClick={(e) => {
                    e.preventDefault();
                    scrollToSection(s.id);
                  }}
                  aria-current={active === s.id ? "true" : undefined}
                  className={cn(
                    "block rounded-md px-2.5 py-1.5 text-[13.5px] transition-colors",
                    active === s.id ? "bg-white font-medium text-ink shadow-card ring-1 ring-line" : "text-muted hover:text-ink",
                  )}
                >
                  {s.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="min-w-0 space-y-5">
          {/* Section nav (mobile / tablet) */}
          <nav aria-label="Editor sections" className="scrollbar-thin -mx-1 flex gap-1 overflow-x-auto px-1 pb-1 xl:hidden">
            {SECTIONS.map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => scrollToSection(s.id)}
                className={cn(
                  "shrink-0 rounded-full border px-3 py-1 text-[12.5px] font-medium",
                  active === s.id ? "border-ink/20 bg-white text-ink" : "border-transparent text-muted hover:text-ink",
                )}
              >
                {s.label}
              </button>
            ))}
          </nav>

          {copilotChanged ? (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-brand-200 bg-brand-50/60 px-4 py-3 text-[13.5px]">
              <span className="text-ink-2">The Copilot saved a new version of this agent while you had unsaved edits.</span>
              <button type="button" onClick={reloadFromServer} className={buttonClass.secondary}>
                Load its version (discard my edits)
              </button>
            </div>
          ) : null}
          {saveError ? (
            <ErrorNote>
              <p className="font-medium text-ink">{saveError.message}</p>
              {saveError.issues.length ? (
                <ul className="mt-1.5 space-y-1">
                  {saveError.issues.map((issue, i) => (
                    <li key={i}>
                      <button
                        type="button"
                        onClick={() => scrollToSection(sectionForPath(issue.path))}
                        className="text-left hover:underline"
                      >
                        {issue.path ? <code className="mr-1.5 font-mono text-[12px] text-ink">{issue.path}</code> : null}
                        {issue.message}
                      </button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </ErrorNote>
          ) : null}
          {actionError ? <ErrorNote>{actionError}</ErrorNote> : null}
          {catalogError ? (
            <ErrorNote>Couldn&apos;t load the voice list ({catalogError}).</ErrorNote>
          ) : null}
          {loadedVersion !== null ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-sky-500/20 bg-sky-500/[0.06] px-3 py-2.5 text-[13px] text-ink-2">
              <span className="inline-flex items-center gap-2">
                <History size={14} className="text-sky-500" /> Version {loadedVersion} is loaded into the editor. Save to restore it as a new version.
              </span>
              <button type="button" onClick={discard} className={cn(buttonClass.secondary, "h-8")}>
                Discard
              </button>
            </div>
          ) : null}

          <div className="rounded-xl border border-line bg-white px-4 py-4 sm:px-5">
            <Field label="Description" htmlFor="agent-description" hint="Internal note shown in the agent list. Not sent to the model.">
              <TextInput
                id="agent-description"
                value={draft.description}
                onChange={(e) => setField("description", e.target.value)}
                placeholder="What this agent is for"
                maxLength={300}
              />
            </Field>
          </div>

          <AgentSection {...props} />
          <ModelsSection {...props} agentId={agent.id} />
          <TurnTakingSection {...props} />
          <CallSection {...props} />
          <ToolsSection {...props} />
          <AnalysisSection {...props} />
          <DeploySection
            {...props}
            agentId={agent.id}
            version={agent.version}
            isPublic={draft.is_public}
            phoneNumbers={draft.phone_numbers}
            dirty={dirty}
            onIsPublic={(v) => setField("is_public", v)}
            onPhoneNumbers={(v) => setField("phone_numbers", v)}
            onLoadVersion={loadVersion}
          />
        </div>

        <aside aria-label="Test call" className="min-w-0 lg:sticky lg:top-[136px] lg:self-start">
          <TestCallPanel
            agentId={agent.id}
            callable={!readOnly || agent.is_public}
            agentName={config.agent_name || draft.name}
            version={agent.version}
            dirty={dirty}
            variableNames={variableNames}
            defaults={config.variables}
            onSave={save}
          />
        </aside>
      </div>
    </main>
  );
}
