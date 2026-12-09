"use client";

import { ChevronRight, Info } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { EndOfTurnMode, TurnModel, TurnTakingConfig } from "@/lib/types";
import { Field, Segmented, SelectInput, Slider, Stepper, Toggle } from "../ui";
import { Panel, patchBlock, Section, type SectionProps } from "./shared";

const EOT_HELP: Record<EndOfTurnMode, string> = {
  auto: "Smart Turn decides when the caller has finished (recommended).",
  smart_turn: "Pipecat Smart Turn v3, a small audio model running on the server, listens for a finished thought.",
  silence: "Ends the turn after a fixed stretch of silence. Simple and predictable, but slower and can cut off slow speakers.",
};

const EOT_LABEL: Record<Exclude<EndOfTurnMode, "auto">, string> = {
  smart_turn: "Smart Turn",
  silence: "Silence timeout",
};

/** What the runtime will actually use (mirrors app/agents/turns.py). */
export function effectiveEndOfTurn(cfg: TurnTakingConfig): Exclude<EndOfTurnMode, "auto"> {
  return cfg.end_of_turn === "auto" ? "smart_turn" : cfg.end_of_turn;
}

function minWordsHelp(n: number, enabled: boolean): string {
  if (!enabled) return "Interruptions are off: the agent always finishes what it's saying.";
  if (n <= 1) return "Any speech stops the agent, even a cough or “mm-hmm”.";
  if (n <= 3) return `The caller must say ${n} words. Ignores backchannels like “mm-hmm”, “okay” and coughs.`;
  return `The caller must say ${n} words. Only deliberate interruptions stop the agent.`;
}

/** Smart Turn models on the server: the bundled one and any fine-tuned ones. */
function useTurnModels(): TurnModel[] | null {
  const [models, setModels] = useState<TurnModel[] | null>(null);
  useEffect(() => {
    api<{ models: TurnModel[] }>("/api/turn-models")
      .then((r) => setModels(r.models))
      .catch(() => setModels(null));
  }, []);
  return models;
}

function TurnModelPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const models = useTurnModels();
  const known = models?.some((m) => m.name === value) ?? true;
  return (
    <Field
      label="Turn model"
      htmlFor="smart-turn-model"
      hint={
        known
          ? "Fine-tuned models from training/smart_turn/ appear here once their .onnx file is in the models folder. Benchmark one before switching."
          : "This model's file isn't on the server; calls use the bundled model until it is."
      }
    >
      <SelectInput id="smart-turn-model" value={value} onChange={(e) => onChange(e.target.value)} disabled={!models}>
        {!known ? <option value={value}>{value} (missing)</option> : null}
        {(models ?? [{ name: "", label: "smart-turn-v3.2 (bundled)", bundled: true }]).map((m) => (
          <option key={m.name} value={m.name}>
            {m.label}
          </option>
        ))}
      </SelectInput>
    </Field>
  );
}

/** Section 3: barge-in, end-of-turn detection and voice activity detection. */
export function TurnTakingSection({ config, update }: SectionProps) {
  const t = config.turn_taking;
  const set = (patch: Partial<TurnTakingConfig>) => patchBlock(update, "turn_taking", patch);
  const effective = effectiveEndOfTurn(t);

  return (
    <Section
      id="turns"
      title="Turn-taking & interruptions"
      description="How the agent decides when to speak, and when the caller can cut it off."
    >
      <Panel title="Interruptions">
        <Toggle
          checked={t.interruptions_enabled}
          onChange={(v) => set({ interruptions_enabled: v })}
          label="Allow interruptions"
          description="The caller can talk over the agent and it stops mid-sentence (barge-in)."
        />
        <Field label="Words needed to interrupt" hint={minWordsHelp(t.interruption_min_words, t.interruptions_enabled)}>
          <Stepper
            label="words needed to interrupt"
            value={t.interruption_min_words}
            min={0}
            max={Math.max(5, t.interruption_min_words)}
            onChange={(v) => set({ interruption_min_words: v })}
            disabled={!t.interruptions_enabled}
          />
        </Field>
        <Toggle
          checked={t.mute_during_first_message}
          onChange={(v) => set({ mute_during_first_message: v })}
          label="Ignore the caller during the first message"
          description="The greeting always plays in full."
        />
        <Toggle
          checked={t.mute_during_tool_calls}
          onChange={(v) => set({ mute_during_tool_calls: v })}
          label="Ignore the caller while a tool runs"
          description="Avoids a second request while a webhook is still answering."
        />
      </Panel>

      <Panel title="End of turn">
        <Segmented<EndOfTurnMode>
          label="End-of-turn detection"
          value={t.end_of_turn}
          onChange={(v) => set({ end_of_turn: v })}
          options={[
            { value: "auto", label: "Auto" },
            { value: "smart_turn", label: "Smart Turn" },
            { value: "silence", label: "Silence" },
          ]}
        />
        <p className="text-[13px] leading-snug text-muted">{EOT_HELP[t.end_of_turn]}</p>
        <p className="flex items-start gap-1.5 text-[12.5px] text-ink-2">
          <Info size={14} className="mt-px shrink-0 text-faint" />
          <span>
            This agent will use <span className="font-medium">{EOT_LABEL[effective]}</span>
            .
          </span>
        </p>

        {t.end_of_turn === "silence" ? (
          <Slider
            label="Silence before the turn ends"
            value={t.silence_timeout_secs}
            min={0.2}
            max={5}
            step={0.1}
            onChange={(v) => set({ silence_timeout_secs: v })}
            format={(v) => `${v.toFixed(1)} s`}
            hint="Shorter feels snappier; longer gives slow speakers room to pause."
          />
        ) : null}

        {effective === "smart_turn" ? (
          <Slider
            label="Longest wait when unsure"
            value={t.smart_turn_max_wait_secs}
            min={0.5}
            max={3}
            step={0.1}
            onChange={(v) => set({ smart_turn_max_wait_secs: v })}
            format={(v) => `${v.toFixed(1)} s`}
            hint="If Smart Turn thinks the caller is mid-sentence, the agent still answers after this much silence."
          />
        ) : null}

        {effective === "smart_turn" ? (
          <TurnModelPicker value={t.smart_turn_model ?? ""} onChange={(v) => set({ smart_turn_model: v })} />
        ) : null}

      </Panel>

      <details className="group rounded-lg border border-line-2">
        <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-2.5 text-[13px] font-semibold text-ink select-none [&::-webkit-details-marker]:hidden">
          <ChevronRight size={15} className="text-faint transition-transform group-open:rotate-90" />
          Voice activity detection (advanced)
        </summary>
        <div className="grid gap-4 border-t border-line-2 p-4 sm:grid-cols-3">
          <Slider
            label="Confidence"
            value={t.vad_confidence}
            min={0.3}
            max={0.95}
            step={0.05}
            onChange={(v) => set({ vad_confidence: v })}
            format={(v) => v.toFixed(2)}
            hint="Higher ignores more background noise."
          />
          <Slider
            label="Start after"
            value={t.vad_start_secs}
            min={0.05}
            max={1}
            step={0.05}
            onChange={(v) => set({ vad_start_secs: v })}
            format={(v) => `${v.toFixed(2)} s`}
            hint="Speech needed before it counts."
          />
          <Slider
            label="Stop after"
            value={t.vad_stop_secs}
            min={0.1}
            max={2}
            step={0.05}
            onChange={(v) => set({ vad_stop_secs: v })}
            format={(v) => `${v.toFixed(2)} s`}
            hint="Silence before speech is over."
          />
        </div>
      </details>
    </Section>
  );
}
