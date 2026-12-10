"use client";

import { KeyRound } from "lucide-react";
import { useId } from "react";
import type { StackEntry } from "@/lib/types";
import { Badge, ChipsInput, Field, NumberInput, SelectInput, Slider } from "../ui";
import { KeytermSuggestions } from "./KeytermSuggestions";
import { Panel, patchBlock, Section, type SectionProps } from "./shared";

const DEFAULT_VOICE = "hi-IN-SwaraNeural";

/** The fixed provider behind one stage, with whether this server has its key. */
function StackRow({ stage, entry }: { stage: string; entry: StackEntry | undefined }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 py-2.5">
      <div className="min-w-0">
        <p className="text-[12px] uppercase tracking-wide text-faint">{stage}</p>
        <p className="text-[14px] font-medium text-ink">
          {entry ? `${entry.label} · ${entry.model_label}` : "…"}
        </p>
        {entry?.notes ? <p className="text-[12.5px] text-muted">{entry.notes}</p> : null}
      </div>
      {entry && !entry.key_present ? (
        <Badge tone="warn" title="Add the API key to the server's .env to run it live">
          <KeyRound size={11} /> Key missing, will use mock
        </Badge>
      ) : null}
    </div>
  );
}

/** Section 2: the fixed Hinglish stack, plus the voice and the settings an agent picks. */
export function ModelsSection({ config, update, catalog, agentId }: SectionProps & { agentId: string }) {
  const uid = useId();
  const { stt, llm, tts } = config;
  const voices = catalog?.tts.voices ?? [];

  return (
    <Section
      id="models"
      title="Voice & models"
      description="Every agent speaks Hinglish on the same stack and follows the caller between Hindi and English. Choose the voice and tune the rest."
    >
      <Panel title="Stack">
        <div className="-my-2.5 divide-y divide-line-2">
          <StackRow stage="Speech-to-text" entry={catalog?.stt} />
          <StackRow stage="Language model" entry={catalog?.llm} />
          <StackRow stage="Text-to-speech" entry={catalog?.tts} />
        </div>
      </Panel>

      <Panel title="Voice">
        <p className="text-[12.5px] text-muted">The agent&apos;s persona follows the voice: a female voice speaks as a woman, using feminine Hindi forms.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Voice" htmlFor={`${uid}-voice`}>
            <SelectInput
              id={`${uid}-voice`}
              value={tts.voice ?? DEFAULT_VOICE}
              onChange={(e) => patchBlock(update, "tts", { voice: e.target.value === DEFAULT_VOICE ? null : e.target.value })}
            >
              {voices.length ? (
                voices.map((v) => (
                  <option key={v.id} value={v.id}>
                    {[v.label, v.gender].filter(Boolean).join(" · ")}
                  </option>
                ))
              ) : (
                <option value={tts.voice ?? DEFAULT_VOICE}>{tts.voice ?? DEFAULT_VOICE}</option>
              )}
            </SelectInput>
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
      </Panel>

      <Panel title="Recognition & replies">
        <Field label="Keyterms" hint="Names and jargon the recognizer should favour: product names, people, places. Enter to add.">
          <ChipsInput
            label="Keyterms"
            value={stt.keyterms}
            onChange={(keyterms) => patchBlock(update, "stt", { keyterms })}
            placeholder="e.g. Zivo, Andheri"
          />
          <KeytermSuggestions
            agentId={agentId}
            keyterms={stt.keyterms}
            onAdd={(term) => patchBlock(update, "stt", { keyterms: [...stt.keyterms, term] })}
          />
        </Field>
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
                  Default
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
      </Panel>
    </Section>
  );
}
