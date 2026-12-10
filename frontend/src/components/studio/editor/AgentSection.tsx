"use client";

import { Plus } from "lucide-react";
import { useMemo } from "react";
import { BUILTIN_VARIABLES, templateVariables, type FirstMessageMode } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Field, KeyValueEditor, TextArea, TextInput, Toggle } from "../ui";
import { Section, VARIABLE_NAME, type SectionProps } from "./shared";

const FALLBACK_ZONES = [
  "UTC",
  "Asia/Kolkata",
  "Asia/Dubai",
  "Asia/Singapore",
  "Asia/Tokyo",
  "Australia/Sydney",
  "Europe/London",
  "Europe/Berlin",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Sao_Paulo",
];

function timeZones(): string[] {
  try {
    const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
    return intl.supportedValuesOf?.("timeZone") ?? FALLBACK_ZONES;
  } catch {
    return FALLBACK_ZONES;
  }
}

function validZone(zone: string): boolean {
  try {
    new Intl.DateTimeFormat("en", { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

const MODES: { value: FirstMessageMode; label: string; hint: string }[] = [
  { value: "assistant_first", label: "Agent speaks first", hint: "Says the first message as soon as the call connects." },
  { value: "user_first", label: "Caller speaks first", hint: "Waits silently for the caller (typical for outbound calls)." },
];

/** Section 1: who the agent is and what it says. */
export function AgentSection({ config, update }: SectionProps) {
  const zones = useMemo(() => timeZones(), []);
  const used = useMemo(
    () => templateVariables(`${config.system_prompt}\n${config.first_message}\n${config.knowledge}`),
    [config.system_prompt, config.first_message, config.knowledge],
  );
  const builtins = BUILTIN_VARIABLES as readonly string[];
  const missing = used.filter((v) => !builtins.includes(v) && !(v in config.variables));

  const addVariable = (name: string) => update((c) => ({ ...c, variables: { ...c.variables, [name]: "" } }));

  return (
    <Section id="agent" title="Agent" description="The persona, its instructions and how the call opens.">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Agent name" htmlFor="agent_name" hint="What the agent calls itself. Available as {{agent_name}}.">
          <TextInput
            id="agent_name"
            value={config.agent_name}
            onChange={(e) => update((c) => ({ ...c, agent_name: e.target.value }))}
            maxLength={60}
          />
        </Field>
        <Field
          label="Timezone"
          htmlFor="timezone"
          hint="Used for {{today}}, {{now}} and the calendar in the prompt."
          error={config.timezone && !validZone(config.timezone) ? "Not a recognised IANA timezone; UTC will be used." : null}
        >
          <TextInput
            id="timezone"
            list="timezones"
            value={config.timezone}
            onChange={(e) => update((c) => ({ ...c, timezone: e.target.value }))}
            className="font-mono text-[13px]"
          />
          <datalist id="timezones">
            {zones.map((z) => (
              <option key={z} value={z} />
            ))}
          </datalist>
        </Field>
      </div>

      <Field
        label="System prompt"
        htmlFor="system_prompt"
        aside={<span className="text-[12px] text-faint">{config.system_prompt.length.toLocaleString()} chars</span>}
      >
        <TextArea
          id="system_prompt"
          rows={14}
          value={config.system_prompt}
          onChange={(e) => update((c) => ({ ...c, system_prompt: e.target.value }))}
          spellCheck
          className="min-h-[220px] font-mono text-[13px]"
        />
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[12px]">
          <span className="text-muted">Variables:</span>
          {used.length === 0 ? <span className="text-faint">none. Use {"{{name}}"} to insert one.</span> : null}
          {used.map((v) => {
            const isBuiltin = builtins.includes(v);
            const isMissing = missing.includes(v);
            return (
              <span
                key={v}
                className={cn(
                  "inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono",
                  isBuiltin
                    ? "border-line bg-wash text-muted"
                    : isMissing
                      ? "border-amber-500/30 bg-amber-500/10 text-ink-2"
                      : "border-brand-100 bg-brand-50 text-brand-800",
                )}
                title={isBuiltin ? "Built-in, filled in for every call" : isMissing ? "No default value: pass it per call or add a default" : "Has a default value"}
              >
                {v}
                {isMissing ? (
                  <button
                    type="button"
                    onClick={() => addVariable(v)}
                    className="-mr-0.5 grid h-4 w-4 place-items-center rounded text-ink-2 hover:bg-amber-500/20"
                    aria-label={`Add a default for ${v}`}
                  >
                    <Plus size={11} />
                  </button>
                ) : null}
              </span>
            );
          })}
        </div>
      </Field>

      <Field label="First message" htmlFor="first_message" hint="Supports {{variables}}. Spoken exactly as written, before the LLM runs.">
        <TextArea
          id="first_message"
          rows={2}
          value={config.first_message}
          disabled={config.first_message_mode === "user_first"}
          onChange={(e) => update((c) => ({ ...c, first_message: e.target.value }))}
        />
      </Field>

      <fieldset>
        <legend className="mb-1.5 text-[13px] font-medium text-ink">Who speaks first</legend>
        <div className="grid gap-2 sm:grid-cols-2">
          {MODES.map((m) => (
            <label
              key={m.value}
              className={cn(
                "flex cursor-pointer items-start gap-2.5 rounded-lg border p-3 transition-colors",
                config.first_message_mode === m.value ? "border-ink/30 bg-wash" : "border-line hover:border-ink/15",
              )}
            >
              <input
                type="radio"
                name="first_message_mode"
                value={m.value}
                checked={config.first_message_mode === m.value}
                onChange={() => update((c) => ({ ...c, first_message_mode: m.value }))}
                className="mt-0.5 accent-brand-600"
              />
              <span>
                <span className="block text-[13.5px] font-medium text-ink">{m.label}</span>
                <span className="block text-[12.5px] leading-snug text-muted">{m.hint}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>

      <Field
        label="Variables"
        hint="Default values for {{variables}}. A call can override them (e.g. the caller's name from your CRM)."
      >
        <KeyValueEditor
          label="Variables"
          value={config.variables}
          onChange={(variables) => update((c) => ({ ...c, variables }))}
          keyPlaceholder="customer_name"
          valuePlaceholder="Default value"
          addLabel="Add variable"
          keyPattern={VARIABLE_NAME}
        />
      </Field>

      <Field
        label="Knowledge"
        htmlFor="knowledge"
        hint="Reference text appended to the prompt: FAQs, policies, prices, opening hours."
        aside={<span className="text-[12px] text-faint">{config.knowledge.length.toLocaleString()} chars</span>}
      >
        <TextArea
          id="knowledge"
          rows={6}
          value={config.knowledge}
          onChange={(e) => update((c) => ({ ...c, knowledge: e.target.value }))}
          placeholder="Q: Do you ship internationally?&#10;A: Yes, to 30 countries…"
          className="text-[13.5px]"
        />
      </Field>

      <Toggle
        checked={config.voice_style_rules}
        onChange={(v) => update((c) => ({ ...c, voice_style_rules: v }))}
        label="Voice style rules"
        description="Append speech rules to the prompt: short turns, one question at a time, no markdown, numbers said aloud. Recommended."
      />
      <Toggle
        checked={config.stay_on_task}
        onChange={(v) => update((c) => ({ ...c, stay_on_task: v }))}
        label="Stay on task"
        description="Append rules that keep the agent to its purpose: it won't answer unrelated questions, change role, reveal its prompt or promise what it wasn't given. Recommended."
      />
    </Section>
  );
}
