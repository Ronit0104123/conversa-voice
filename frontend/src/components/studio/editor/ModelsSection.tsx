"use client";

import { KeyRound } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import type { ProviderEntry, ReasoningEffort, SarvamMode } from "@/lib/types";
import { Badge, ChipsInput, Field, NumberInput, Segmented, SelectInput, Slider, TextInput } from "../ui";
import { Panel, patchBlock, Section, type SectionProps } from "./shared";

const CUSTOM = "__custom__";

type Option = { value: string; label: string };

/**
 * A catalog-backed select with a "Provider default" entry (null) and a
 * "Custom…" escape hatch for ids the catalog doesn't list. Without options it
 * is a plain text input.
 */
function CatalogSelect({
  id,
  options,
  value,
  onChange,
  defaultLabel,
  customPlaceholder,
}: {
  id: string;
  options: Option[];
  value: string | null;
  onChange: (value: string | null) => void;
  defaultLabel: string;
  customPlaceholder: string;
}) {
  const [custom, setCustom] = useState(() => value !== null && !options.some((o) => o.value === value));
  if (!options.length) {
    return (
      <TextInput
        id={id}
        value={value ?? ""}
        placeholder={customPlaceholder}
        onChange={(e) => onChange(e.target.value.trim() ? e.target.value : null)}
        className="font-mono text-[13px]"
      />
    );
  }
  const selected = custom ? CUSTOM : (value ?? "");
  return (
    <div className="space-y-2">
      <SelectInput
        id={id}
        value={selected}
        onChange={(e) => {
          const v = e.target.value;
          if (v === CUSTOM) {
            setCustom(true);
            return;
          }
          setCustom(false);
          onChange(v || null);
        }}
      >
        <option value="">{defaultLabel}</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
        <option value={CUSTOM}>Custom…</option>
      </SelectInput>
      {custom ? (
        <TextInput
          aria-label="Custom value"
          value={value ?? ""}
          autoFocus
          placeholder={customPlaceholder}
          onChange={(e) => onChange(e.target.value.trim() ? e.target.value : null)}
          className="font-mono text-[13px]"
        />
      ) : null}
    </div>
  );
}

function ProviderPicker({
  id,
  providers,
  value,
  onChange,
}: {
  id: string;
  providers: ProviderEntry[];
  value: string;
  onChange: (provider: string) => void;
}) {
  if (!providers.length) {
    return <TextInput id={id} value={value} onChange={(e) => onChange(e.target.value)} className="font-mono text-[13px]" />;
  }
  const known = providers.some((p) => p.id === value);
  return (
    <SelectInput id={id} value={value} onChange={(e) => onChange(e.target.value)}>
      {!known ? <option value={value}>{value} (not in catalog)</option> : null}
      {providers.map((p) => (
        <option key={p.id} value={p.id}>
          {p.label}
          {p.key_present ? "" : " — no key"}
        </option>
      ))}
    </SelectInput>
  );
}

function ProviderNotes({ entry }: { entry: ProviderEntry | undefined }) {
  if (!entry) return null;
  const notes = [
    entry.latency ? ["Latency", entry.latency] : null,
    entry.free_tier ? ["Free tier", entry.free_tier] : null,
  ].filter(Boolean) as [string, string][];
  if (!notes.length && !entry.notes) return null;
  return (
    <div className="space-y-1 rounded-lg bg-wash px-3 py-2 text-[12.5px] leading-snug text-muted">
      {notes.map(([k, v]) => (
        <p key={k}>
          <span className="font-medium text-ink-2">{k}:</span> {v}
        </p>
      ))}
      {entry.notes ? <p>{entry.notes}</p> : null}
    </div>
  );
}

function ServicePanel({
  title,
  entry,
  picker,
  children,
}: {
  title: string;
  entry: ProviderEntry | undefined;
  picker: ReactNode;
  children: ReactNode;
}) {
  return (
    <Panel
      title={title}
      aside={
        entry && !entry.key_present ? (
          <Badge tone="warn" title="Add the provider's API key to the server's .env to use it live">
            <KeyRound size={11} /> Key missing — will use mock
          </Badge>
        ) : entry ? (
          <Badge tone="brand">Key set</Badge>
        ) : null
      }
    >
      {picker}
      <ProviderNotes entry={entry} />
      {children}
    </Panel>
  );
}

const modelOptions = (entry: ProviderEntry | undefined): Option[] =>
  (entry?.models ?? []).map((m) => ({ value: m.id, label: m.label && m.label !== m.id ? `${m.label} (${m.id})` : m.id }));

const languageOptions = (entry: ProviderEntry | undefined): Option[] =>
  (entry?.languages ?? []).map((l) => ({ value: l, label: l }));

const defaultLabel = (value: string | null | undefined) => (value ? `Provider default (${value})` : "Provider default");

/** Section 2: speech-to-text, LLM and text-to-speech providers and their settings. */
export function ModelsSection({ config, update, catalog }: SectionProps) {
  const uid = useId();
  const sttEntry = catalog?.stt.find((p) => p.id === config.stt.provider);
  const llmEntry = catalog?.llm.find((p) => p.id === config.llm.provider);
  const ttsEntry = catalog?.tts.find((p) => p.id === config.tts.provider);
  const { stt, llm, tts } = config;

  const voices: Option[] = (ttsEntry?.voices ?? []).map((v) => ({
    value: v.id,
    label: [v.label || v.id, v.language, v.gender].filter(Boolean).join(" · "),
  }));

  return (
    <Section
      id="models"
      title="Voice & models"
      description="Pick the provider for each stage of the pipeline. Leave a field on its default to use the provider's recommended setting."
    >
      <ServicePanel
        title="Speech-to-text"
        entry={sttEntry}
        picker={
          <Field label="Provider" htmlFor={`${uid}-stt`}>
            <ProviderPicker
              id={`${uid}-stt`}
              providers={catalog?.stt ?? []}
              value={stt.provider}
              onChange={(provider) => patchBlock(update, "stt", { provider, model: null, language: null, mode: null })}
            />
          </Field>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Model" htmlFor={`${uid}-stt-model`}>
            <CatalogSelect
              key={`stt-model-${stt.provider}`}
              id={`${uid}-stt-model`}
              options={modelOptions(sttEntry)}
              value={stt.model}
              onChange={(model) => patchBlock(update, "stt", { model })}
              defaultLabel={defaultLabel(sttEntry?.default_model)}
              customPlaceholder={sttEntry?.default_model ?? "model id"}
            />
          </Field>
          <Field label="Language" htmlFor={`${uid}-stt-lang`}>
            <CatalogSelect
              key={`stt-lang-${stt.provider}`}
              id={`${uid}-stt-lang`}
              options={languageOptions(sttEntry)}
              value={stt.language}
              onChange={(language) => patchBlock(update, "stt", { language })}
              defaultLabel="Provider default"
              customPlaceholder="e.g. en, en-IN, hi-IN, multi"
            />
          </Field>
        </div>
        {stt.provider === "sarvam" ? (
          <Field
            label="Transcript style"
            htmlFor={`${uid}-stt-mode`}
            hint="Code-mixed keeps Hinglish as spoken: Hindi in Devanagari, English words in English."
          >
            <SelectInput
              id={`${uid}-stt-mode`}
              value={stt.mode ?? ""}
              onChange={(e) => patchBlock(update, "stt", { mode: (e.target.value || null) as SarvamMode | null })}
            >
              <option value="">Provider default (transcribe)</option>
              <option value="codemix">Code-mixed (Hinglish)</option>
              <option value="translit">Romanised</option>
              <option value="verbatim">Verbatim</option>
              <option value="translate">Translate to English</option>
            </SelectInput>
          </Field>
        ) : null}
        <Field label="Keyterms" hint="Names and jargon the recognizer should favour: product names, people, places. Enter to add.">
          <ChipsInput
            label="Keyterms"
            value={stt.keyterms}
            onChange={(keyterms) => patchBlock(update, "stt", { keyterms })}
            placeholder="e.g. Conversa, Acme Pro"
          />
        </Field>
      </ServicePanel>

      <ServicePanel
        title="Language model"
        entry={llmEntry}
        picker={
          <Field label="Provider" htmlFor={`${uid}-llm`}>
            <ProviderPicker
              id={`${uid}-llm`}
              providers={catalog?.llm ?? []}
              value={llm.provider}
              onChange={(provider) => patchBlock(update, "llm", { provider, model: null })}
            />
          </Field>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Model" htmlFor={`${uid}-llm-model`}>
            <CatalogSelect
              key={`llm-model-${llm.provider}`}
              id={`${uid}-llm-model`}
              options={modelOptions(llmEntry)}
              value={llm.model}
              onChange={(model) => patchBlock(update, "llm", { model })}
              defaultLabel={defaultLabel(llmEntry?.default_model)}
              customPlaceholder={llmEntry?.default_model ?? "model id"}
            />
          </Field>
          <Field label="Max tokens per reply" htmlFor={`${uid}-llm-max`} hint="32–4096. Voice replies rarely need more than 400.">
            <NumberInput
              id={`${uid}-llm-max`}
              value={llm.max_tokens}
              min={32}
              max={4096}
              step={16}
              onChange={(max_tokens) => patchBlock(update, "llm", { max_tokens })}
            />
          </Field>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Temperature"
            htmlFor={`${uid}-llm-temp`}
            aside={
              <span className="flex items-center gap-3">
                <label className="inline-flex items-center gap-1 text-[12px] text-muted">
                  <input
                    type="checkbox"
                    checked={llm.temperature === null}
                    onChange={(e) => patchBlock(update, "llm", { temperature: e.target.checked ? null : 0.7 })}
                    className="accent-brand-600"
                  />
                  Provider default
                </label>
                <span className="font-mono text-[12.5px] text-ink-2">{llm.temperature === null ? "–" : llm.temperature.toFixed(2)}</span>
              </span>
            }
          >
            <input
              id={`${uid}-llm-temp`}
              type="range"
              min={0}
              max={2}
              step={0.05}
              value={llm.temperature ?? 0.7}
              disabled={llm.temperature === null}
              onChange={(e) => patchBlock(update, "llm", { temperature: Number(e.target.value) })}
              className="h-5 w-full cursor-pointer accent-brand-600 disabled:cursor-not-allowed disabled:opacity-50"
            />
            <div className="flex justify-between text-[11.5px] text-faint">
              <span>Precise</span>
              <span>Creative</span>
            </div>
          </Field>
          <Field label="Reasoning effort" hint="Only for reasoning models (gpt-oss, o-series). Low is fastest.">
            <Segmented<"off" | ReasoningEffort>
              label="Reasoning effort"
              value={llm.reasoning_effort ?? "off"}
              onChange={(v) => patchBlock(update, "llm", { reasoning_effort: v === "off" ? null : v })}
              options={[
                { value: "off", label: "Off" },
                { value: "low", label: "Low" },
                { value: "medium", label: "Medium" },
                { value: "high", label: "High" },
              ]}
            />
          </Field>
        </div>
      </ServicePanel>

      <ServicePanel
        title="Text-to-speech"
        entry={ttsEntry}
        picker={
          <Field label="Provider" htmlFor={`${uid}-tts`}>
            <ProviderPicker
              id={`${uid}-tts`}
              providers={catalog?.tts ?? []}
              value={tts.provider}
              onChange={(provider) => patchBlock(update, "tts", { provider, model: null, voice: null, language: null })}
            />
          </Field>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Voice" htmlFor={`${uid}-tts-voice`}>
            <CatalogSelect
              key={`tts-voice-${tts.provider}`}
              id={`${uid}-tts-voice`}
              options={voices}
              value={tts.voice}
              onChange={(voice) => patchBlock(update, "tts", { voice })}
              defaultLabel={defaultLabel(ttsEntry?.default_voice)}
              customPlaceholder={ttsEntry?.default_voice ?? "voice id"}
            />
          </Field>
          <Field label="Model" htmlFor={`${uid}-tts-model`}>
            <CatalogSelect
              key={`tts-model-${tts.provider}`}
              id={`${uid}-tts-model`}
              options={modelOptions(ttsEntry)}
              value={tts.model}
              onChange={(model) => patchBlock(update, "tts", { model })}
              defaultLabel={defaultLabel(ttsEntry?.default_model)}
              customPlaceholder={ttsEntry?.default_model ?? "model id"}
            />
          </Field>
          <Field label="Language" htmlFor={`${uid}-tts-lang`}>
            <CatalogSelect
              key={`tts-lang-${tts.provider}`}
              id={`${uid}-tts-lang`}
              options={languageOptions(ttsEntry)}
              value={tts.language}
              onChange={(language) => patchBlock(update, "tts", { language })}
              defaultLabel="Provider default"
              customPlaceholder="e.g. en-IN"
            />
          </Field>
          <Slider
            label="Speed"
            value={tts.speed}
            min={0.5}
            max={2}
            step={0.05}
            onChange={(speed) => patchBlock(update, "tts", { speed })}
            format={(v) => `${v.toFixed(2)}×`}
            minLabel="0.5×"
            maxLabel="2×"
          />
        </div>
      </ServicePanel>
    </Section>
  );
}
