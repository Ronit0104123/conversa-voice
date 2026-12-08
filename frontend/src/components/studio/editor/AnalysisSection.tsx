"use client";

import { Plus, Trash2 } from "lucide-react";
import { useId } from "react";
import type { AnalysisConfig, AnalysisField, AnalysisFieldType } from "@/lib/types";
import { cn } from "@/lib/utils";
import { buttonClass, ChipsInput, Field, IconButton, SelectInput, TextInput, Toggle } from "../ui";
import { Panel, Section, TOOL_NAME, type SectionProps } from "./shared";

const TYPES: { value: AnalysisFieldType; label: string }[] = [
  { value: "choice", label: "Choice" },
  { value: "text", label: "Text" },
  { value: "boolean", label: "Yes / no" },
  { value: "number", label: "Number" },
];

function FieldEditor({
  field,
  onChange,
  onRemove,
  duplicate,
}: {
  field: AnalysisField;
  onChange: (patch: Partial<AnalysisField>) => void;
  onRemove: () => void;
  duplicate: boolean;
}) {
  const uid = useId();
  const nameError = !field.name
    ? "Required"
    : !TOOL_NAME.test(field.name)
      ? "Letters, digits and _ only"
      : duplicate
        ? "Already used"
        : null;
  return (
    <div className="space-y-3 rounded-lg border border-line-2 p-3.5">
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_140px_auto] sm:items-start">
        <Field label="Name" htmlFor={`${uid}-name`} error={nameError}>
          <TextInput
            id={`${uid}-name`}
            value={field.name}
            onChange={(e) => onChange({ name: e.target.value.replace(/\s+/g, "_") })}
            placeholder="disposition"
            className="font-mono"
          />
        </Field>
        <Field label="Type" htmlFor={`${uid}-type`}>
          <SelectInput id={`${uid}-type`} value={field.type} onChange={(e) => onChange({ type: e.target.value as AnalysisFieldType })}>
            {TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </SelectInput>
        </Field>
        <IconButton label={`Remove ${field.name || "field"}`} onClick={onRemove} className="sm:mt-6">
          <Trash2 size={15} />
        </IconButton>
      </div>
      <Field label="What it means" htmlFor={`${uid}-desc`} hint="The model reads this to decide the value, so be specific.">
        <TextInput
          id={`${uid}-desc`}
          value={field.description}
          onChange={(e) => onChange({ description: e.target.value })}
          placeholder="The final state of the order at the end of the call"
        />
      </Field>
      {field.type === "choice" ? (
        <Field label="Choices" error={field.choices.length ? null : "Add at least one choice"}>
          <ChipsInput label="Choices" value={field.choices} onChange={(choices) => onChange({ choices })} placeholder="confirmed, cancelled…" />
        </Field>
      ) : null}
    </div>
  );
}

/** Post-call analysis: structured results pulled from every transcript. */
export function AnalysisSection({ config, update }: SectionProps) {
  const uid = useId();
  const a = config.analysis;
  const set = (patch: Partial<AnalysisConfig>) => update((c) => ({ ...c, analysis: { ...c.analysis, ...patch } }));
  const setField = (index: number, patch: Partial<AnalysisField>) =>
    update((c) => {
      const fields = c.analysis.fields.map((f, i) => (i === index ? { ...f, ...patch } : f));
      const renamed = patch.name !== undefined && c.analysis.outcome_field === c.analysis.fields[index].name;
      const lostChoice = patch.type !== undefined && patch.type !== "choice" && c.analysis.outcome_field === fields[index].name;
      const outcome_field = renamed ? (patch.name ?? "") : lostChoice ? "" : c.analysis.outcome_field;
      return { ...c, analysis: { ...c.analysis, fields, outcome_field } };
    });
  const removeField = (index: number) =>
    update((c) => {
      const removed = c.analysis.fields[index];
      return {
        ...c,
        analysis: {
          ...c.analysis,
          fields: c.analysis.fields.filter((_, i) => i !== index),
          outcome_field: c.analysis.outcome_field === removed.name ? "" : c.analysis.outcome_field,
        },
      };
    });
  const addField = () => set({ fields: [...a.fields, { name: "", type: "choice", description: "", choices: [] }] });

  const names = a.fields.map((f) => f.name);
  const choiceFields = a.fields.filter((f) => f.type === "choice" && f.name);

  return (
    <Section
      id="analysis"
      title="Post-call analysis"
      description="After every call, the agent's model reads the transcript and fills in these fields. Campaigns use them as each contact's result."
    >
      <Toggle
        checked={a.enabled}
        onChange={(enabled) => set({ enabled })}
        label="Analyse calls"
        description="Runs once per call after hang-up, so it never adds latency to the conversation."
      />
      <div className={cn("space-y-5", !a.enabled && "pointer-events-none opacity-55")} aria-disabled={!a.enabled}>
        <Toggle checked={a.summary} onChange={(summary) => set({ summary })} label="Write a short summary" />
        <Panel
          title="Fields"
          aside={
            <button type="button" onClick={addField} className={cn(buttonClass.ghost, "h-7 px-2 text-[12.5px]")}>
              <Plus size={13} /> Add field
            </button>
          }
        >
          {a.fields.length === 0 ? (
            <p className="text-[13px] text-muted">
              No fields yet. A choice field like <code className="font-mono text-[12.5px]">disposition</code> is the most
              useful start.
            </p>
          ) : (
            a.fields.map((field, i) => (
              <FieldEditor
                key={i}
                field={field}
                onChange={(patch) => setField(i, patch)}
                onRemove={() => removeField(i)}
                duplicate={names.indexOf(field.name) !== i}
              />
            ))
          )}
        </Panel>
        <Field
          label="Headline result"
          htmlFor={`${uid}-outcome`}
          hint="A choice field shown as the call's result in call logs and campaign reports."
        >
          <SelectInput id={`${uid}-outcome`} value={a.outcome_field} onChange={(e) => set({ outcome_field: e.target.value })}>
            <option value="">None</option>
            {choiceFields.map((f) => (
              <option key={f.name} value={f.name}>
                {f.name}
              </option>
            ))}
          </SelectInput>
        </Field>
      </div>
    </Section>
  );
}
