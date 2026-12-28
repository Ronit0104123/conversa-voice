"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { TurnModel } from "@/lib/types";
import { Field, SelectInput } from "../ui";

/** Which Smart Turn model the agent uses. Hidden until one has been retrained;
 * models that didn't beat the current one are listed but can't be picked. */
export function TurnModelPicker({ value, onChange }: { value: string; onChange: (name: string) => void }) {
  const [models, setModels] = useState<TurnModel[]>([]);

  useEffect(() => {
    let live = true;
    api<{ models: TurnModel[] }>("/api/turn-models")
      .then((r) => live && setModels(r.models))
      .catch(() => live && setModels([])); // optional: the editor works without it
    return () => {
      live = false;
    };
  }, []);

  if (models.length < 2 && !value) return null;
  const chosen = models.find((m) => m.name === value);
  return (
    <Field
      label="Smart Turn model"
      htmlFor="smart-turn-model"
      hint={
        value && !chosen?.live_ok
          ? `Calls use the bundled model instead: ${chosen?.reason ?? "this one is missing"}.`
          : "A model retrained on this agent's calls can be picked once it beat the one in use on callers it never heard."
      }
    >
      <SelectInput id="smart-turn-model" value={value} onChange={(e) => onChange(e.target.value)}>
        {value && !chosen ? <option value={value}>{value}</option> : null}
        {models.map((m) => (
          <option key={m.name} value={m.name} disabled={!m.live_ok}>
            {m.live_ok ? m.label : `${m.label} (${m.reason})`}
          </option>
        ))}
      </SelectInput>
    </Field>
  );
}
