"use client";

import { Braces, ChevronRight, ListTree, Plus, Sparkles, Trash2, X } from "lucide-react";
import { useId, useState } from "react";
import {
  emptyToolParameters,
  type JsonSchemaProperty,
  type ToolParameters,
  type WebhookTool,
} from "@/lib/types";
import { API_URL, cn } from "@/lib/utils";
import { Badge, buttonClass, Field, IconButton, KeyValueEditor, NumberInput, SelectInput, TextArea, TextInput, Toggle } from "../ui";
import { patchBlock, Section, TOOL_NAME, type SectionProps } from "./shared";

// ── Built-in demo tools (served by the backend, §3.4) ─────────────────────────
function demoTool(name: string, description: string, properties: Record<string, JsonSchemaProperty>, required: string[]): WebhookTool {
  return {
    name,
    description,
    parameters: { type: "object", properties, required },
    url: `${API_URL}/api/demo-tools/${name}`,
    method: "POST",
    headers: {},
    timeout_secs: 10,
    speak_on_start: "",
    enabled: true,
  };
}

export function demoTools(): WebhookTool[] {
  return [
    demoTool(
      "check_availability",
      "Find open appointment slots. Call before offering times to the caller.",
      {
        date: { type: "string", description: "Preferred date as YYYY-MM-DD (optional)" },
        time_of_day: { type: "string", description: "Preferred time of day", enum: ["morning", "afternoon", "evening", "any"] },
      },
      [],
    ),
    demoTool(
      "book_appointment",
      "Book a slot returned by check_availability once the caller has chosen it and given their name.",
      {
        slot_id: { type: "string", description: "slot_id from check_availability" },
        name: { type: "string", description: "Caller's full name" },
        phone: { type: "string", description: "Callback number (optional)" },
        purpose: { type: "string", description: "What the appointment is for (optional)" },
      },
      ["slot_id", "name"],
    ),
    demoTool(
      "save_lead",
      "Save a qualified lead once you have at least the caller's name and what they need.",
      {
        name: { type: "string", description: "Caller's name" },
        company: { type: "string", description: "Company name" },
        need: { type: "string", description: "What they are looking for" },
        budget: { type: "string", description: "Budget, as the caller said it" },
        timeline: { type: "string", description: "When they want to start" },
        email: { type: "string", description: "Email address" },
        phone: { type: "string", description: "Phone number" },
      },
      ["name"],
    ),
    demoTool(
      "reserve_table",
      "Reserve a restaurant table after confirming date, time, party size and name with the caller.",
      {
        date: { type: "string", description: "Date as YYYY-MM-DD" },
        time: { type: "string", description: "Time as HH:MM, 24-hour" },
        party_size: { type: "integer", description: "Number of guests" },
        name: { type: "string", description: "Name for the reservation" },
      },
      ["date", "time", "party_size", "name"],
    ),
  ];
}

// ── Parameters editor ─────────────────────────────────────────────────────────
const PARAM_TYPES = ["string", "number", "integer", "boolean"];

type ParamRow = { id: number; name: string; type: string; description: string; required: boolean; extra: Record<string, unknown> };

function rowsFromSchema(schema: ToolParameters, nextId: () => number): ParamRow[] {
  const required = new Set(schema.required ?? []);
  return Object.entries(schema.properties ?? {}).map(([name, prop]) => {
    const { type, description, ...extra } = prop ?? {};
    return { id: nextId(), name, type: typeof type === "string" ? type : "string", description: description ?? "", required: required.has(name), extra };
  });
}

function schemaFromRows(rows: ParamRow[], base: ToolParameters): ToolParameters {
  const properties: Record<string, JsonSchemaProperty> = {};
  const required: string[] = [];
  for (const r of rows) {
    const name = r.name.trim();
    if (!name) continue;
    properties[name] = { ...r.extra, type: r.type, ...(r.description.trim() ? { description: r.description } : {}) };
    if (r.required) required.push(name);
  }
  return { ...base, type: "object", properties, required };
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

// Stable React keys for rows and cards (the data itself has no ids).
let seq = 0;
const nextId = () => seq++;

function ParamsEditor({ value, onChange }: { value: ToolParameters; onChange: (value: ToolParameters) => void }) {
  const [mode, setMode] = useState<"rows" | "json">("rows");
  const [rows, setRows] = useState<ParamRow[]>(() => rowsFromSchema(value, nextId));
  const [json, setJson] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [prev, setPrev] = useState(value);
  // Adopt changes made elsewhere (JSON mode, a loaded version).
  if (prev !== value) {
    setPrev(value);
    if (!same(schemaFromRows(rows, value), value)) setRows(rowsFromSchema(value, nextId));
  }

  const commitRows = (next: ParamRow[]) => {
    setRows(next);
    const schema = schemaFromRows(next, value);
    if (!same(schema, value)) onChange(schema);
  };
  const edit = (id: number, patch: Partial<ParamRow>) => commitRows(rows.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  const names = rows.map((r) => r.name.trim());

  const toJson = () => {
    setJson(JSON.stringify(value, null, 2));
    setJsonError(null);
    setMode("json");
  };
  const onJson = (text: string) => {
    setJson(text);
    try {
      const parsed = JSON.parse(text);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("Must be a JSON object.");
      if (parsed.type !== "object") throw new Error('Top-level "type" must be "object".');
      if (parsed.properties !== undefined && (typeof parsed.properties !== "object" || Array.isArray(parsed.properties)))
        throw new Error('"properties" must be an object.');
      if (parsed.required !== undefined && !Array.isArray(parsed.required)) throw new Error('"required" must be an array.');
      setJsonError(null);
      onChange({ properties: {}, required: [], ...parsed });
    } catch (e) {
      setJsonError(e instanceof Error ? e.message : "Invalid JSON");
    }
  };

  return (
    <div className="rounded-lg border border-line-2">
      <div className="flex items-center justify-between gap-2 border-b border-line-2 bg-wash/60 px-3 py-2">
        <span className="text-[13px] font-medium text-ink">Parameters</span>
        <button
          type="button"
          onClick={() => (mode === "rows" ? toJson() : setMode("rows"))}
          disabled={mode === "json" && Boolean(jsonError)}
          className={cn(buttonClass.ghost, "h-7 px-2 text-[12.5px]")}
        >
          {mode === "rows" ? <Braces size={13} /> : <ListTree size={13} />}
          {mode === "rows" ? "Edit JSON" : "Edit as rows"}
        </button>
      </div>
      {mode === "json" ? (
        <div className="p-3">
          <TextArea
            aria-label="Parameters JSON Schema"
            rows={10}
            value={json}
            onChange={(e) => onJson(e.target.value)}
            spellCheck={false}
            className="font-mono text-[12.5px]"
          />
          {jsonError ? <p className="mt-1.5 text-[12.5px] text-coral-500">{jsonError}</p> : <p className="mt-1.5 text-[12.5px] text-muted">JSON Schema for the arguments object.</p>}
        </div>
      ) : (
        <div className="space-y-2 p-3">
          {rows.length === 0 ? <p className="text-[13px] text-faint">No parameters: the tool is called with an empty object.</p> : null}
          {rows.map((r, i) => {
            const dup = r.name.trim() && names.indexOf(r.name.trim()) !== i;
            const bad = r.name.trim() && !TOOL_NAME.test(r.name.trim());
            return (
              <div key={r.id} className="rounded-lg border border-line-2 p-2.5">
                <div className="grid grid-cols-[minmax(0,1fr)_110px_auto] items-center gap-2 sm:grid-cols-[minmax(0,0.9fr)_110px_minmax(0,1.6fr)_auto_auto]">
                  <TextInput
                    aria-label={`Parameter ${i + 1} name`}
                    value={r.name}
                    placeholder="name"
                    onChange={(e) => edit(r.id, { name: e.target.value })}
                    className={cn("font-mono text-[13px]", (dup || bad) && "border-coral-500/50")}
                  />
                  <SelectInput aria-label={`Parameter ${i + 1} type`} value={r.type} onChange={(e) => edit(r.id, { type: e.target.value })} className="text-[13px]">
                    {[...new Set([...PARAM_TYPES, r.type])].map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </SelectInput>
                  <TextInput
                    aria-label={`Parameter ${i + 1} description`}
                    value={r.description}
                    placeholder="Description the LLM reads"
                    onChange={(e) => edit(r.id, { description: e.target.value })}
                    className="col-span-3 row-start-2 text-[13px] sm:col-span-1 sm:row-start-auto"
                  />
                  <label className="col-start-3 row-start-1 inline-flex items-center gap-1.5 text-[12.5px] text-ink-2 sm:col-start-auto sm:row-start-auto">
                    <input type="checkbox" checked={r.required} onChange={(e) => edit(r.id, { required: e.target.checked })} className="accent-brand-600" />
                    Required
                  </label>
                  <IconButton label={`Remove parameter ${r.name || i + 1}`} onClick={() => commitRows(rows.filter((x) => x.id !== r.id))} className="hidden sm:grid">
                    <X size={15} />
                  </IconButton>
                </div>
                {Object.keys(r.extra).length ? (
                  <p className="mt-1.5 font-mono text-[11.5px] text-faint">+ {Object.keys(r.extra).join(", ")} (edit in JSON)</p>
                ) : null}
                {dup ? <p className="mt-1 text-[12px] text-coral-500">Duplicate parameter name.</p> : null}
                {bad ? <p className="mt-1 text-[12px] text-coral-500">Use letters, digits and _ only.</p> : null}
                <button
                  type="button"
                  onClick={() => commitRows(rows.filter((x) => x.id !== r.id))}
                  className="mt-2 text-[12.5px] font-medium text-muted hover:text-coral-500 sm:hidden"
                >
                  Remove
                </button>
              </div>
            );
          })}
          <button
            type="button"
            onClick={() => setRows([...rows, { id: nextId(), name: "", type: "string", description: "", required: false, extra: {} }])}
            className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[13px] font-medium text-ink-2 hover:bg-wash"
          >
            <Plus size={14} /> Add parameter
          </button>
        </div>
      )}
    </div>
  );
}

// ── One tool ──────────────────────────────────────────────────────────────────
function toolProblems(tool: WebhookTool, index: number, all: WebhookTool[]): { name?: string; url?: string } {
  const out: { name?: string; url?: string } = {};
  if (!TOOL_NAME.test(tool.name)) out.name = "Letters, digits and _ only (max 64), not starting with a digit.";
  else if (tool.name === "end_call") out.name = "end_call is a built-in tool name.";
  else if (all.findIndex((t) => t.name === tool.name) !== index) out.name = "Another tool already uses this name.";
  if (!/^https?:\/\/\S+$/.test(tool.url.trim())) out.url = "Enter a full http:// or https:// URL.";
  return out;
}

function hostOf(url: string): string {
  try {
    const u = new URL(url);
    return `${u.host}${u.pathname}`;
  } catch {
    return url || "no URL";
  }
}

function ToolCard({
  tool,
  index,
  all,
  open,
  onToggle,
  onChange,
  onRemove,
}: {
  tool: WebhookTool;
  index: number;
  all: WebhookTool[];
  open: boolean;
  onToggle: () => void;
  onChange: (tool: WebhookTool) => void;
  onRemove: () => void;
}) {
  const uid = useId();
  const problems = toolProblems(tool, index, all);
  const invalid = Boolean(problems.name || problems.url);
  const set = (patch: Partial<WebhookTool>) => onChange({ ...tool, ...patch });
  return (
    <div className={cn("rounded-lg border bg-white", invalid ? "border-coral-500/40" : "border-line")}>
      <div className="flex items-center gap-2 px-3 py-2">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={open}
          aria-controls={`${uid}-body`}
          className="flex min-w-0 flex-1 items-center gap-2 rounded-md py-1 text-left"
        >
          <ChevronRight size={15} className={cn("shrink-0 text-faint transition-transform", open && "rotate-90")} />
          <span className={cn("truncate font-mono text-[13.5px] font-medium", tool.enabled ? "text-ink" : "text-faint")}>
            {tool.name || "unnamed_tool"}
          </span>
          <Badge className="hidden sm:inline-flex">{tool.method}</Badge>
          <span className="hidden min-w-0 truncate text-[12.5px] text-muted md:inline">{hostOf(tool.url)}</span>
          {invalid ? <Badge tone="danger">Needs fixing</Badge> : null}
        </button>
        <label className="inline-flex shrink-0 items-center gap-1.5 text-[12.5px] text-muted">
          <input type="checkbox" checked={tool.enabled} onChange={(e) => set({ enabled: e.target.checked })} className="accent-brand-600" />
          <span className="hidden sm:inline">Enabled</span>
          <span className="sr-only sm:hidden">Enable {tool.name}</span>
        </label>
        <IconButton label={`Remove ${tool.name || "tool"}`} onClick={onRemove}>
          <Trash2 size={15} />
        </IconButton>
      </div>
      {open ? (
        <div id={`${uid}-body`} className="space-y-4 border-t border-line-2 p-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name" htmlFor={`${uid}-name`} error={problems.name} hint="The function name the LLM calls.">
              <TextInput id={`${uid}-name`} value={tool.name} onChange={(e) => set({ name: e.target.value })} className="font-mono text-[13px]" maxLength={64} />
            </Field>
            <Field label="Timeout" htmlFor={`${uid}-timeout`} hint="1–30 seconds.">
              <NumberInput id={`${uid}-timeout`} value={tool.timeout_secs} min={1} max={30} step={1} suffix="sec" onChange={(v) => set({ timeout_secs: v })} />
            </Field>
          </div>
          <Field label="Description" htmlFor={`${uid}-desc`} hint="Tell the LLM when to call this tool and what it does. This matters more than anything else here.">
            <TextArea id={`${uid}-desc`} rows={2} value={tool.description} onChange={(e) => set({ description: e.target.value })} />
          </Field>
          <ParamsEditor value={tool.parameters} onChange={(parameters) => set({ parameters })} />
          <div className="grid gap-4 sm:grid-cols-[110px_minmax(0,1fr)]">
            <Field label="Method" htmlFor={`${uid}-method`}>
              <SelectInput id={`${uid}-method`} value={tool.method} onChange={(e) => set({ method: e.target.value as WebhookTool["method"] })}>
                <option value="POST">POST</option>
                <option value="GET">GET</option>
              </SelectInput>
            </Field>
            <Field label="URL" htmlFor={`${uid}-url`} error={problems.url}>
              <TextInput
                id={`${uid}-url`}
                type="url"
                value={tool.url}
                placeholder="https://api.example.com/tools/lookup"
                onChange={(e) => set({ url: e.target.value })}
                className="font-mono text-[13px]"
              />
            </Field>
          </div>
          <p className="-mt-2 text-[12.5px] leading-snug text-muted">
            Receives <code className="font-mono text-[12px]">{`{"tool", "arguments", "call": {"id", "agent_id", "variables"}}`}</code>. The JSON response is
            handed to the LLM as the result.
          </p>
          <Field label="Headers" hint="Sent with every request, e.g. Authorization.">
            <KeyValueEditor label="Headers" value={tool.headers} onChange={(headers) => set({ headers })} keyPlaceholder="Authorization" valuePlaceholder="Bearer …" addLabel="Add header" />
          </Field>
          <Field label="Say while it runs" htmlFor={`${uid}-speak`} hint="Optional, spoken as written while the request is in flight (e.g. “One moment.”). Leave empty for silence.">
            <TextInput id={`${uid}-speak`} value={tool.speak_on_start} onChange={(e) => set({ speak_on_start: e.target.value })} />
          </Field>
        </div>
      ) : null}
    </div>
  );
}

function uniqueName(base: string, taken: string[]): string {
  if (!taken.includes(base)) return base;
  let n = 2;
  while (taken.includes(`${base}_${n}`)) n++;
  return `${base}_${n}`;
}

/** Section 5: webhook tools the LLM can call, plus the built-in end_call. */
export function ToolsSection({ config, update }: SectionProps) {
  const tools = config.tools;
  // Stable keys for tool cards (tools have no ids); rebuilt if the list is replaced wholesale.
  const [keys, setKeys] = useState<number[]>(() => tools.map(() => nextId()));
  const [open, setOpen] = useState<Set<number>>(new Set());
  if (keys.length !== tools.length) setKeys(tools.map(() => nextId()));

  const setTools = (next: WebhookTool[], nextKeys: number[]) => {
    setKeys(nextKeys);
    update((c) => ({ ...c, tools: next }));
  };

  const addTool = () => {
    const key = nextId();
    const tool: WebhookTool = {
      name: uniqueName("new_tool", tools.map((t) => t.name)),
      description: "",
      parameters: emptyToolParameters(),
      url: "",
      method: "POST",
      headers: {},
      timeout_secs: 10,
      speak_on_start: "",
      enabled: true,
    };
    setTools([...tools, tool], [...keys, key]);
    setOpen((s) => new Set(s).add(key));
  };

  const addDemoTools = () => {
    const taken = tools.map((t) => t.name);
    const extra = demoTools().filter((t) => !taken.includes(t.name));
    if (!extra.length) return;
    setTools([...tools, ...extra], [...keys, ...extra.map(() => nextId())]);
  };

  const missingDemo = demoTools().filter((d) => !tools.some((t) => t.name === d.name)).length;

  return (
    <Section
      id="tools"
      title="Tools"
      description="Functions the agent can call mid-conversation. Each one is a webhook your server answers."
      actions={
        <>
          <button type="button" onClick={addDemoTools} disabled={!missingDemo} className={buttonClass.secondary} title="Insert Conversa's built-in demo endpoints">
            <Sparkles size={14} /> Use demo tools
          </button>
          <button type="button" onClick={addTool} className={buttonClass.primary}>
            <Plus size={15} /> Add tool
          </button>
        </>
      }
    >
      <div className="space-y-2">
        <div className="flex items-center gap-2 rounded-lg border border-line-2 bg-wash px-3 py-2.5">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="font-mono text-[13.5px] font-medium text-ink">end_call</span>
              <Badge>Built-in</Badge>
            </div>
            <p className="mt-0.5 text-[12.5px] text-muted">Hangs up after the caller confirms they need nothing else.</p>
          </div>
          <div className="shrink-0">
            <Toggle
              checked={config.call.end_call_enabled}
              onChange={(v) => patchBlock(update, "call", { end_call_enabled: v })}
              label={<span className="sr-only">Enable end_call</span>}
            />
          </div>
        </div>
        {tools.map((tool, i) => {
          const key = keys[i] ?? -1 - i;
          return (
            <ToolCard
              key={key}
              tool={tool}
              index={i}
              all={tools}
              open={open.has(key)}
              onToggle={() =>
                setOpen((s) => {
                  const next = new Set(s);
                  if (next.has(key)) next.delete(key);
                  else next.add(key);
                  return next;
                })
              }
              onChange={(t) => update((c) => ({ ...c, tools: c.tools.map((x, j) => (j === i ? t : x)) }))}
              onRemove={() => setTools(tools.filter((_, j) => j !== i), keys.filter((_, j) => j !== i))}
            />
          );
        })}
        {tools.length === 0 ? (
          <p className="px-1 pt-1 text-[13px] text-muted">
            No webhook tools yet. Add one, or insert the demo tools (availability, booking, leads, reservations) to try tool calling right away.
          </p>
        ) : null}
      </div>
    </Section>
  );
}
