"use client";

import { LoaderCircle } from "lucide-react";
import { useId, useState } from "react";
import type { CampaignSettings, RetryOn } from "@/lib/types";
import { cn } from "@/lib/utils";
import { buttonClass, Field, NumberInput, TextInput } from "../ui";
import { DAYS, hhmm } from "./status";

const RETRY_ON: { value: RetryOn; label: string }[] = [
  { value: "no_answer", label: "No answer" },
  { value: "busy", label: "Busy" },
  { value: "failed", label: "Call failed" },
  { value: "no_conversation", label: "Voicemail / silence" },
];

const normalize = (s: CampaignSettings): CampaignSettings => ({
  ...s,
  window: { ...s.window, start: hhmm(s.window.start), end: hhmm(s.window.end) },
});

function toggle<T>(list: T[], item: T): T[] {
  return list.includes(item) ? list.filter((x) => x !== item) : [...list, item];
}

function problems(s: CampaignSettings): string | null {
  if (!s.window.days.length) return "Pick at least one calling day.";
  if (!s.window.start || !s.window.end || s.window.start >= s.window.end) return "Calling hours must start before they end.";
  if (s.from_number && !/^\+\d{8,15}$/.test(s.from_number)) return "Caller ID must be in +E.164 form, e.g. +14155550123.";
  return null;
}

/** Calling hours, retries and pacing. Editable while the campaign is a draft or paused. */
export function SettingsForm({
  settings,
  editable,
  defaultFromNumber,
  onSave,
}: {
  settings: CampaignSettings;
  editable: boolean;
  defaultFromNumber: string | null;
  onSave: (settings: CampaignSettings) => Promise<void>;
}) {
  const uid = useId();
  const [draft, setDraft] = useState(() => normalize(settings));
  const [saved, setSaved] = useState(settings);
  const [saving, setSaving] = useState(false);
  if (saved !== settings) {
    setSaved(settings);
    setDraft(normalize(settings));
  }

  const dirty = JSON.stringify(draft) !== JSON.stringify(normalize(settings));
  const problem = problems(draft);
  const set = (patch: Partial<CampaignSettings>) => setDraft((d) => ({ ...d, ...patch }));
  const setWindow = (patch: Partial<CampaignSettings["window"]>) => setDraft((d) => ({ ...d, window: { ...d.window, ...patch } }));
  const setRetry = (patch: Partial<CampaignSettings["retry"]>) => setDraft((d) => ({ ...d, retry: { ...d.retry, ...patch } }));

  const save = async () => {
    setSaving(true);
    try {
      await onSave(draft);
    } finally {
      setSaving(false);
    }
  };

  const chip = (active: boolean) =>
    cn(
      "rounded-md border px-2.5 py-1 text-[12.5px] font-medium transition-colors disabled:cursor-not-allowed",
      active ? "border-ink bg-ink text-white" : "border-line bg-white text-ink-2 hover:bg-wash",
    );

  return (
    <fieldset disabled={!editable} className="space-y-5">
      <Field label="Calling days">
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Calling days">
          {DAYS.map((day, i) => (
            <button
              key={day}
              type="button"
              aria-pressed={draft.window.days.includes(i)}
              onClick={() => setWindow({ days: toggle(draft.window.days, i).sort((a, b) => a - b) })}
              className={chip(draft.window.days.includes(i))}
            >
              {day}
            </button>
          ))}
        </div>
      </Field>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="From" htmlFor={`${uid}-start`}>
          <TextInput id={`${uid}-start`} type="time" value={draft.window.start} onChange={(e) => setWindow({ start: e.target.value })} />
        </Field>
        <Field label="Until" htmlFor={`${uid}-end`}>
          <TextInput id={`${uid}-end`} type="time" value={draft.window.end} onChange={(e) => setWindow({ end: e.target.value })} />
        </Field>
        <Field label="Time zone" htmlFor={`${uid}-tz`}>
          <TextInput id={`${uid}-tz`} value={draft.window.timezone} onChange={(e) => setWindow({ timezone: e.target.value.trim() })} />
        </Field>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Attempts per contact" htmlFor={`${uid}-attempts`}>
          <NumberInput id={`${uid}-attempts`} value={draft.retry.max_attempts} min={1} max={10} onChange={(max_attempts) => setRetry({ max_attempts })} />
        </Field>
        <Field label="Wait between attempts" htmlFor={`${uid}-wait`}>
          <NumberInput
            id={`${uid}-wait`}
            value={draft.retry.retry_after_minutes}
            min={5}
            max={10080}
            suffix="min"
            onChange={(retry_after_minutes) => setRetry({ retry_after_minutes })}
          />
        </Field>
      </div>
      <Field label="Retry when">
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Retry when">
          {RETRY_ON.map((r) => (
            <button
              key={r.value}
              type="button"
              aria-pressed={draft.retry.retry_on.includes(r.value)}
              onClick={() => setRetry({ retry_on: toggle(draft.retry.retry_on, r.value) })}
              className={chip(draft.retry.retry_on.includes(r.value))}
            >
              {r.label}
            </button>
          ))}
        </div>
      </Field>

      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Calls at once" htmlFor={`${uid}-concurrent`}>
          <NumberInput
            id={`${uid}-concurrent`}
            value={draft.max_concurrent_calls}
            min={1}
            max={50}
            onChange={(max_concurrent_calls) => set({ max_concurrent_calls })}
          />
        </Field>
        <Field label="Calls per minute" htmlFor={`${uid}-cpm`}>
          <NumberInput id={`${uid}-cpm`} value={draft.calls_per_minute} min={1} max={120} onChange={(calls_per_minute) => set({ calls_per_minute })} />
        </Field>
        <Field label="Caller ID" htmlFor={`${uid}-from`} hint={defaultFromNumber ? `Blank uses ${defaultFromNumber}` : undefined}>
          <TextInput
            id={`${uid}-from`}
            value={draft.from_number}
            onChange={(e) => set({ from_number: e.target.value.replace(/[^\d+]/g, "") })}
            placeholder={defaultFromNumber ?? "+14155550123"}
            className="font-mono"
          />
        </Field>
      </div>

      {editable ? (
        <div className="flex items-center justify-end gap-3">
          {problem ? <p className="text-[12.5px] text-coral-500">{problem}</p> : null}
          {dirty ? (
            <button type="button" className={buttonClass.ghost} onClick={() => setDraft(normalize(settings))}>
              Discard
            </button>
          ) : null}
          <button type="button" className={buttonClass.primary} onClick={save} disabled={!dirty || !!problem || saving}>
            {saving ? <LoaderCircle size={14} className="animate-spin" /> : null}
            Save settings
          </button>
        </div>
      ) : null}
    </fieldset>
  );
}
