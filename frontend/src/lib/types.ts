/**
 * Types shared by the Studio and the voice components.
 *
 * `AgentConfig` mirrors backend/app/agents/schema.py field for field (that file
 * is the source of truth); the API types mirror backend/app/api/routes.py.
 */

// ── Agent config (schema.py) ──────────────────────────────────────────────────
export type SarvamMode = "transcribe" | "codemix" | "translit" | "verbatim" | "translate";

export type STTConfig = {
  provider: string;
  model: string | null;
  language: string | null;
  keyterms: string[];
  /** Sarvam only; "codemix" keeps Hinglish as spoken. */
  mode: SarvamMode | null;
};

export type ReasoningEffort = "low" | "medium" | "high";

export type LLMConfig = {
  provider: string;
  model: string | null;
  temperature: number | null;
  max_tokens: number;
  reasoning_effort: ReasoningEffort | null;
};

export type TTSConfig = {
  provider: string;
  model: string | null;
  voice: string | null;
  language: string | null;
  speed: number;
};

export type EndOfTurnMode = "auto" | "stt" | "smart_turn" | "silence";

export type TurnTakingConfig = {
  interruptions_enabled: boolean;
  interruption_min_words: number;
  mute_during_first_message: boolean;
  mute_during_tool_calls: boolean;
  end_of_turn: EndOfTurnMode;
  silence_timeout_secs: number;
  eot_threshold: number;
  eot_timeout_ms: number;
  vad_confidence: number;
  vad_start_secs: number;
  vad_stop_secs: number;
};

export type CallConfig = {
  idle_timeout_secs: number;
  idle_prompt: string;
  max_idle_checks: number;
  idle_goodbye: string;
  max_duration_secs: number;
  max_duration_message: string;
  end_call_enabled: boolean;
  max_reply_words: number;
  one_question_per_turn: boolean;
};

export type JsonSchemaProperty = {
  type?: string;
  description?: string;
  [key: string]: unknown;
};

export type ToolParameters = {
  type: "object";
  properties: Record<string, JsonSchemaProperty>;
  required: string[];
  [key: string]: unknown;
};

export type WebhookTool = {
  name: string;
  description: string;
  parameters: ToolParameters;
  url: string;
  method: "POST" | "GET";
  headers: Record<string, string>;
  timeout_secs: number;
  speak_on_start: string;
  min_agent_turns: number;
  enabled: boolean;
};

export type WebhooksConfig = {
  post_call_url: string;
  headers: Record<string, string>;
};

export type AnalysisFieldType = "text" | "choice" | "boolean" | "number";

export type AnalysisField = {
  name: string;
  type: AnalysisFieldType;
  description: string;
  choices: string[];
};

export type AnalysisConfig = {
  enabled: boolean;
  summary: boolean;
  fields: AnalysisField[];
  /** The choice field shown as the call's headline result. */
  outcome_field: string;
};

export type FirstMessageMode = "assistant_first" | "user_first";

export type AgentConfig = {
  agent_name: string;
  system_prompt: string;
  knowledge: string;
  voice_style_rules: boolean;
  first_message: string;
  first_message_mode: FirstMessageMode;
  variables: Record<string, string>;
  timezone: string;
  stt: STTConfig;
  llm: LLMConfig;
  tts: TTSConfig;
  turn_taking: TurnTakingConfig;
  call: CallConfig;
  tools: WebhookTool[];
  webhooks: WebhooksConfig;
  analysis: AnalysisConfig;
};

/** Schema defaults, so a partial document from the API never breaks the editor. */
export function defaultAgentConfig(): AgentConfig {
  return {
    agent_name: "Ava",
    system_prompt: "You are {{agent_name}}, a friendly and concise voice assistant.",
    knowledge: "",
    voice_style_rules: true,
    first_message: "Hi, this is {{agent_name}}. How can I help you today?",
    first_message_mode: "assistant_first",
    variables: {},
    timezone: "Asia/Kolkata",
    stt: { provider: "deepgram_flux", model: null, language: null, keyterms: [], mode: null },
    llm: { provider: "ollama", model: null, temperature: null, max_tokens: 400, reasoning_effort: "low" },
    tts: { provider: "sarvam", model: null, voice: null, language: null, speed: 1.0 },
    turn_taking: {
      interruptions_enabled: true,
      interruption_min_words: 0,
      mute_during_first_message: false,
      mute_during_tool_calls: true,
      end_of_turn: "auto",
      silence_timeout_secs: 0.8,
      eot_threshold: 0.7,
      eot_timeout_ms: 5000,
      vad_confidence: 0.7,
      vad_start_secs: 0.2,
      vad_stop_secs: 0.2,
    },
    call: {
      idle_timeout_secs: 12,
      idle_prompt: "The caller has been silent for a while. Briefly and kindly check whether they're still there.",
      max_idle_checks: 2,
      idle_goodbye: "It sounds like we got disconnected. Feel free to call back anytime. Goodbye!",
      max_duration_secs: 600,
      max_duration_message: "We've reached the time limit for this call. Thanks for calling, goodbye!",
      end_call_enabled: true,
      max_reply_words: 40,
      one_question_per_turn: true,
    },
    tools: [],
    webhooks: { post_call_url: "", headers: {} },
    analysis: { enabled: false, summary: true, fields: [], outcome_field: "" },
  };
}

export function emptyToolParameters(): ToolParameters {
  return { type: "object", properties: {}, required: [] };
}

/** Fill any missing keys with schema defaults (one level into each section). */
export function withDefaults(partial: Partial<AgentConfig> | null | undefined): AgentConfig {
  const d = defaultAgentConfig();
  const p = partial ?? {};
  return {
    ...d,
    ...p,
    variables: { ...(p.variables ?? {}) },
    stt: { ...d.stt, ...p.stt, keyterms: [...(p.stt?.keyterms ?? [])] },
    llm: { ...d.llm, ...p.llm },
    tts: { ...d.tts, ...p.tts },
    turn_taking: { ...d.turn_taking, ...p.turn_taking },
    call: { ...d.call, ...p.call },
    tools: (p.tools ?? []).map((t: Partial<WebhookTool>) => ({
      name: "",
      url: "",
      description: "",
      method: "POST" as const,
      headers: {},
      timeout_secs: 10,
      speak_on_start: "",
      min_agent_turns: 0,
      enabled: true,
      ...t,
      parameters: { ...emptyToolParameters(), ...(t.parameters ?? {}) },
    })),
    webhooks: { ...d.webhooks, ...p.webhooks },
    analysis: {
      ...d.analysis,
      ...p.analysis,
      fields: (p.analysis?.fields ?? []).map((f) => ({
        ...f,
        type: f.type ?? "text",
        description: f.description ?? "",
        choices: f.choices ?? [],
      })),
    },
  };
}

const VAR = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}/g;

/** Placeholder names used in `text`, in order of first appearance (schema.template_variables). */
export function templateVariables(text: string): string[] {
  return [...new Set(Array.from((text || "").matchAll(VAR), (m) => m[1]))];
}

export const BUILTIN_VARIABLES = ["agent_name", "today", "now"] as const;

// ── Catalog & templates (§3.2) ────────────────────────────────────────────────
export type CatalogModel = { id: string; label: string };
export type CatalogVoice = { id: string; label: string; language?: string; gender?: string };

export type ProviderEntry = {
  id: string;
  label: string;
  key_present: boolean;
  free_tier?: string;
  latency?: string;
  notes?: string;
  models: CatalogModel[];
  voices?: CatalogVoice[];
  languages: string[];
  default_model?: string | null;
  default_voice?: string | null;
  owns_turn_detection?: boolean;
};

export type Catalog = { stt: ProviderEntry[]; llm: ProviderEntry[]; tts: ProviderEntry[] };

export type Template = {
  id: string;
  name: string;
  description: string;
  category: string;
  config: AgentConfig;
};

// ── Agents (§3.3) ─────────────────────────────────────────────────────────────
export type StackLabels = { stt: string; llm: string; tts: string };

export type AgentSummary = {
  id: string;
  name: string;
  description: string;
  version: number;
  is_public: boolean;
  phone_numbers: string[];
  archived: boolean;
  updated_at: string;
  created_at: string;
  stack: StackLabels;
  calls: number;
};

export type AgentDetail = AgentSummary & { config: AgentConfig };

/** The editable part of an agent (the PUT body). */
export type AgentDraft = {
  name: string;
  description: string;
  config: AgentConfig;
  is_public: boolean;
  phone_numbers: string[];
};

export type AgentVersion = { version: number; created_at: string };

export type PromptPreview = { system_prompt: string; first_message: string; variables: string[] };

// ── Calls & stats (§3.5) ──────────────────────────────────────────────────────
export type CallOutcome =
  | "completed"
  | "tool_used"
  | "transferred"
  | "abandoned"
  | "idle_timeout"
  | "time_limit"
  | "error"
  | (string & {});

/**
 * The stack a call actually ran on. The runtime owns its exact shape, so it is
 * kept loose here and normalised for display by components/voice/stack.ts.
 */
export type RawStack = Record<string, unknown>;

export type CallSummary = {
  id: string;
  agent_id: string | null;
  agent_name: string | null;
  agent_version: number | null;
  started_at: string | null;
  ended_at: string | null;
  channel: string;
  caller_number: string | null;
  outcome: CallOutcome | null;
  stages: string[];
  duration_secs: number | null;
  turn_count: number;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  estimated_cost_usd: number | null;
  stack: RawStack | null;
  campaign_id?: string | null;
  analysis_outcome?: string | null;
};

export type CallStage = { code: string; at: string; [key: string]: unknown };

export type TranscriptLine = {
  id: number;
  role: "user" | "assistant" | "tool" | "system" | (string & {});
  text: string;
  data: Record<string, unknown> | null;
  interrupted: boolean;
  created_at: string | null;
};

export type CallAnalysis = {
  fields: Record<string, string | number | boolean | null>;
  summary?: string | null;
  outcome?: string | null;
  model?: string;
  latency_ms?: number;
};

export type CallDetail = {
  call: CallSummary;
  stages: CallStage[];
  transcript: TranscriptLine[];
  latency: Record<string, number | null>;
  turn_latencies_ms: number[];
  usage: Record<string, number>;
  analysis?: CallAnalysis | null;
};

export type Stats = {
  total_calls: number;
  calls_today: number;
  outcomes: Record<string, number>;
  median_latency_ms: number | null;
  avg_duration_secs: number | null;
  total_cost_usd: number | null;
  agents: number;
  leads: number;
};

// ── Campaigns (backend/app/campaigns) ─────────────────────────────────────────
export type CampaignStatus = "draft" | "running" | "paused" | "completed" | "cancelled";
export type ContactStatus = "queued" | "dialing" | "in_call" | "completed" | "failed" | "cancelled";
export type RetryOn = "no_answer" | "busy" | "failed" | "no_conversation";

export type CampaignSettings = {
  window: { timezone: string; days: number[]; start: string; end: string };
  retry: { max_attempts: number; retry_after_minutes: number; retry_on: RetryOn[] };
  max_concurrent_calls: number;
  calls_per_minute: number;
  from_number: string;
};

export type CampaignStats = {
  total: number;
  statuses: Partial<Record<ContactStatus, number>>;
  outcomes: Record<string, number>;
};

export type Campaign = {
  id: string;
  name: string;
  agent_id: string;
  agent_name: string | null;
  status: CampaignStatus;
  settings: CampaignSettings;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
  stats: CampaignStats;
};

export type Contact = {
  id: string;
  row: number;
  phone: string;
  variables: Record<string, string>;
  status: ContactStatus;
  attempts: number;
  next_attempt_at: string | null;
  last_result: string | null;
  last_error: string | null;
  outcome: string | null;
  analysis: Record<string, string | number | boolean | null>;
  summary: string | null;
  last_call_id: string | null;
  call_ids: string[];
  updated_at: string | null;
};

export type ImportReport = {
  added: number;
  rejected: number;
  errors: { row: number; reason: string; value: string }[];
  columns: string[];
  phone_column: string;
  variables: string[];
};

export type TelephonyStatus = {
  provider: string;
  configured: boolean;
  missing: string[];
  default_from_number: string | null;
};
