"use client";

import { useId } from "react";
import type { CallConfig } from "@/lib/types";
import { Field, NumberInput, TextArea, TextInput, Toggle } from "../ui";
import { Panel, patchBlock, Section, type SectionProps } from "./shared";

/** Section 4: silence handling, time limits, hang-up, reply length and tool waits. */
export function CallSection({ config, update }: SectionProps) {
  const uid = useId();
  const c = config.call;
  const set = (patch: Partial<CallConfig>) => patchBlock(update, "call", patch);
  const idleOff = c.idle_timeout_secs === 0;

  return (
    <Section id="behaviour" title="Call behaviour" description="What happens on silence, how long calls may run, and how long replies can be.">
      <Panel title="When the caller goes quiet">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Check in after" htmlFor={`${uid}-idle`} hint="Seconds of silence. 0 = never check in.">
            <NumberInput id={`${uid}-idle`} value={c.idle_timeout_secs} min={0} max={120} step={1} suffix="sec" onChange={(v) => set({ idle_timeout_secs: v })} />
          </Field>
          <Field label="Check-ins before hanging up" htmlFor={`${uid}-checks`} hint="0 = never hang up for silence.">
            <NumberInput id={`${uid}-checks`} value={c.max_idle_checks} min={0} max={10} onChange={(v) => set({ max_idle_checks: Math.round(v) })} disabled={idleOff} />
          </Field>
        </div>
        <Field label="Check-in instruction" htmlFor={`${uid}-idle-prompt`} hint="An instruction to the LLM, not a fixed line, so the check-in fits the conversation.">
          <TextArea id={`${uid}-idle-prompt`} rows={2} value={c.idle_prompt} onChange={(e) => set({ idle_prompt: e.target.value })} disabled={idleOff} />
        </Field>
        <Field label="Goodbye after no response" htmlFor={`${uid}-idle-bye`} hint="Spoken as written before hanging up.">
          <TextArea id={`${uid}-idle-bye`} rows={2} value={c.idle_goodbye} onChange={(e) => set({ idle_goodbye: e.target.value })} disabled={idleOff || c.max_idle_checks === 0} />
        </Field>
      </Panel>

      <Panel title="Time limit">
        <Field label="Maximum call length" htmlFor={`${uid}-max`} hint={`30–7200 seconds (${Math.round(c.max_duration_secs / 60)} min).`}>
          <NumberInput id={`${uid}-max`} value={c.max_duration_secs} min={30} max={7200} step={30} suffix="sec" onChange={(v) => set({ max_duration_secs: Math.round(v) })} />
        </Field>
        <Field label="Time-limit message" htmlFor={`${uid}-max-msg`}>
          <TextArea id={`${uid}-max-msg`} rows={2} value={c.max_duration_message} onChange={(e) => set({ max_duration_message: e.target.value })} />
        </Field>
      </Panel>

      <Panel title="Replies and hang-up">
        <Field
          label="Maximum words per reply"
          htmlFor={`${uid}-words`}
          hint="Enforced in code: the reply ends at the first sentence end past this many words. 0 = no limit."
        >
          <NumberInput id={`${uid}-words`} value={c.max_reply_words} min={0} max={400} step={5} suffix="words" onChange={(v) => set({ max_reply_words: Math.round(v) })} />
        </Field>
        <Toggle
          checked={c.one_question_per_turn}
          onChange={(v) => set({ one_question_per_turn: v })}
          label="One question per turn"
          description="End a reply at its first question mark, so the caller is never asked two things at once."
        />
        <Toggle
          checked={c.end_call_enabled}
          onChange={(v) => set({ end_call_enabled: v })}
          label="Agent can hang up"
          description="Adds the built-in end_call tool and hangs up automatically after a mutual goodbye."
        />
      </Panel>

      <Panel title="While a tool runs">
        <Field
          label="Filler"
          htmlFor={`${uid}-filler`}
          hint="Spoken as written when the agent calls a tool without saying anything first. A tool's own “Say while it runs” line replaces it. Leave empty for silence."
        >
          <TextInput id={`${uid}-filler`} value={c.tool_filler} onChange={(e) => set({ tool_filler: e.target.value })} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-[1fr_10rem]">
          <Field label="If it takes longer" htmlFor={`${uid}-wait-msg`} hint="Said once while the caller is still waiting. Leave empty to stay quiet.">
            <TextInput id={`${uid}-wait-msg`} value={c.tool_wait_message} onChange={(e) => set({ tool_wait_message: e.target.value })} />
          </Field>
          <Field label="After" htmlFor={`${uid}-wait`} hint="1–20 seconds.">
            <NumberInput id={`${uid}-wait`} value={c.tool_wait_secs} min={1} max={20} step={0.5} suffix="sec" onChange={(v) => set({ tool_wait_secs: v })} disabled={!c.tool_wait_message.trim()} />
          </Field>
        </div>
      </Panel>

      <Panel title="Before a slow reply">
        <div className="grid gap-4 sm:grid-cols-[1fr_10rem]">
          <Field
            label="Acknowledgment"
            htmlFor={`${uid}-ack`}
            hint="Said at once when the caller stops and the reply needs the model, for example “जी,”. The reply's own repeat of it is dropped. Leave empty to wait silently."
          >
            <TextInput id={`${uid}-ack`} value={c.acknowledgment} onChange={(e) => set({ acknowledgment: e.target.value })} />
          </Field>
          <Field label="After" htmlFor={`${uid}-ack-delay`} hint="0–2 seconds after the caller stops talking.">
            <NumberInput id={`${uid}-ack-delay`} value={c.acknowledgment_delay_secs} min={0} max={2} step={0.05} suffix="sec" onChange={(v) => set({ acknowledgment_delay_secs: v })} disabled={!c.acknowledgment.trim()} />
          </Field>
        </div>
      </Panel>

      <Panel title="Recording">
        <Toggle
          checked={c.record_audio}
          onChange={(v) => set({ record_audio: v })}
          label="Record calls"
          description="Saves the caller and the agent as two tracks, so cut-offs, slow replies and misheard words can be found and fixed. Callers see that the call is recorded. Old recordings are deleted after 30 days unless a turn was flagged."
        />
      </Panel>
    </Section>
  );
}
