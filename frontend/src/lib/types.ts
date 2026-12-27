/**
 * Types shared by the Studio and the voice components.
 *
 * `AgentConfig` mirrors backend/app/agents/schema.py field for field (that file
 * is the source of truth); the API types mirror backend/app/api/routes.py.
 */

// ── Agent config (schema.py) ──────────────────────────────────────────────────
// Every agent speaks Hinglish on one fixed stack: Deepgram Nova-3 → GPT-4.1
// mini → Azure Neural TTS. The provider fields are fixed; the agent picks the rest.
export type STTConfig = {
  provider: "deepgram";
  /** Names and jargon the recognizer should favour. */
  keyterms: string[];
};

export type LLMConfig = {
  provider: "openai";
  model: "gpt-4.1-mini";
  temperature: number | null;
  max_tokens: number;
};

export type TTSConfig = {
  provider: "azure";
  /** An Azure hi-IN voice name; null = hi-IN-SwaraNeural. */
  voice: string | null;
  speed: number;
};

export type EndOfTurnMode = "auto" | "smart_turn" | "silence";

export type TurnTakingConfig = {
  interruptions_enabled: boolean;
  interruption_min_words: number;
  mute_during_first_message: boolean;
  mute_during_tool_calls: boolean;
  end_of_turn: EndOfTurnMode;
  silence_timeout_secs: number;
  smart_turn_max_wait_secs: number;
  /** "" = the bundled Smart Turn; otherwise a retrained model that beat it. */
  smart_turn_model: string;
  vad_confidence: number;
  vad_start_secs: number;
  vad_stop_secs: number;
};

/** GET /api/turn-models: the server refuses a model that isn't live_ok. */
export type TurnModel = { name: string; label: string; live_ok: boolean; reason?: string | null };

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
  tool_filler: string;
  tool_wait_message: string;
  tool_wait_secs: number;
  acknowledgment: string;
  acknowledgment_delay_secs: number;
  record_audio: boolean;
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
  /** Platform rules that keep the agent to its purpose. */
  stay_on_task: boolean;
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
    stay_on_task: true,
    first_message: "Hi, this is {{agent_name}}. How can I help you today?",
    first_message_mode: "assistant_first",
    variables: {},
    timezone: "Asia/Kolkata",
    stt: { provider: "deepgram", keyterms: [] },
    llm: { provider: "openai", model: "gpt-4.1-mini", temperature: null, max_tokens: 400 },
    tts: { provider: "azure", voice: null, speed: 1.0 },
    turn_taking: {
      interruptions_enabled: true,
      interruption_min_words: 0,
      mute_during_first_message: false,
      mute_during_tool_calls: true,
      end_of_turn: "auto",
      silence_timeout_secs: 0.8,
      smart_turn_max_wait_secs: 1.0,
      smart_turn_model: "",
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
      tool_filler: "जी, एक second।",
      tool_wait_message: "बस थोड़ा सा और, अभी check हो रहा है।",
      tool_wait_secs: 3,
      acknowledgment: "",
      acknowledgment_delay_secs: 0.8,
      record_audio: true,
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
export type CatalogVoice = { id: string; label: string; gender?: string };

/** One stage of the fixed stack (GET /api/catalog). */
export type StackEntry = {
  id: string;
  label: string;
  model_label: string;
  model?: string | null;
  notes: string;
  key_present: boolean;
};


export type Catalog = {
  stt: StackEntry;
  llm: StackEntry;
  tts: StackEntry & { voices: CatalogVoice[]; default_voice?: string | null };
};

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
  analysis_outcome?: string | null;
  flag_count?: number;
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
  recording?: CallRecording | null;
  turn_log?: TurnLog;
  flags?: CallFlag[];
  labels?: CallLabel[];
};

// ── Turn log (backend/app/quality/turn_log.py) ───────────────────────────────
/** Seconds on the call's clock, which is also the position in the recording. */
export type Span = [number, number | null];

export type TurnPrediction = { at: number; complete: boolean; p: number };

export type CallerTurn = {
  index: number;
  speech: [number, number][];
  predictions: TurnPrediction[];
  end: number | null;
  ended_by: "model" | "wait_cap" | "silence" | "hangup";
  text: string;
  reply?: Span;
  barge_in: boolean;
  tools?: { name: string; start: number; end: number | null }[];
};

export type TurnLog = { turns: CallerTurn[]; agent_speech: [number, number][] };

// ── Flags (backend/app/quality/flags.py) ────────────────────────────────────
export type FlagType =
  | "cut_off"
  | "late_end"
  | "talked_over"
  | "slow_reply"
  | "slow_tool"
  | "missed_speech"
  | "caller_correction"
  | "agent_asked_again"
  | "asr_mismatch";

/** A turn that probably went wrong, found from the turn log after the call. */
export type CallFlag = {
  type: FlagType;
  stage: "turn_taking" | "latency" | "asr";
  turn: number;
  span: [number, number];
  detail: string;
  model_label?: "complete" | "incomplete";
  decision_at?: number;
  heard?: string;
  second?: string; // what the second listen heard
};

// ── Review (backend/app/quality/labels.py) ──────────────────────────────────
export type LabelAnswer = "complete" | "incomplete" | "unsure" | "corrected" | "confirmed" | "dismissed";

/** A person's answer to one flag. */
export type CallLabel = {
  turn: number;
  flag: FlagType;
  answer: LabelAnswer;
  span: [number, number];
  labelled_at: string;
  decision_at?: number | null;
  heard?: string;
  transcript?: string;
};

export type ReviewItem = {
  call_id: string;
  agent_id: string | null;
  agent_version: number | null;
  started_at: string | null;
  flag: CallFlag;
  text: string;
  reply_text: string;
  speech_start: number | null;
  decision_at: number | null;
  /** End of the audio Smart Turn judged (the VAD stop); a little before decision_at. */
  heard_until: number | null;
  answers: LabelAnswer[];
};

// ── Quality report (backend/app/quality/report.py) ───────────────────────────
export type QualityAggregate = {
  calls: number;
  turns: number;
  flags: Partial<Record<FlagType, number>>;
  /** Flags per caller turn. */
  rates: Partial<Record<FlagType, number>>;
  end_wait_ms: { p50: number | null; p90: number | null };
  reply_ms: { p50: number | null; p90: number | null };
};

export type QualityReport = {
  overall: QualityAggregate;
  by_version: Record<string, QualityAggregate>;
  recent_flags: (CallFlag & { call_id: string; started_at: string | null; agent_version: number | null })[];
};

export type DatasetSummary = {
  asr: { cases: number; corrected: number };
};

export type ReviewQueue = { items: ReviewItem[]; pending: number; answers: Partial<Record<LabelAnswer, number>> };

/** The call's audio file (admins only): stereo FLAC, caller left, agent right. */
export type CallRecording = {
  file: string;
  sample_rate: number;
  channels: string[];
  duration_secs: number;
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

// Turn-settings replay (backend app/quality/turn_tuning.py).
export type TurnTuningRow = {
  vad_stop_secs: number;
  smart_turn_max_wait_secs: number;
  current: boolean;
  turns: number;
  cut_offs: number;
  cut_off_rate: number | null;
  wait_p50_ms: number | null;
  wait_p90_ms: number | null;
  wait_mean_ms: number | null;
  ended_by_model: number | null;
  cost: number | null;
};

export type TurnTuningResult = {
  calls: number;
  turns: number;
  skipped_calls: number;
  model: string;
  agent_version: number;
  current: { vad_stop_secs: number; smart_turn_max_wait_secs: number };
  live: Omit<TurnTuningRow, "vad_stop_secs" | "smart_turn_max_wait_secs" | "current">;
  rows: TurnTuningRow[];
  suggestion: TurnTuningRow | null;
  reason: string;
  cut_off_cost_secs: number;
  finished_at: string;
};

export type TurnTuningStatus =
  | { status: "idle" }
  | { status: "running"; progress: { done: number; total: number }; started_at: string }
  | { status: "done"; result: TurnTuningResult; updated_at?: string }
  | { status: "failed"; error: string; updated_at?: string };

// Speech recognition on reviewed turns (backend app/quality/asr_metrics.py, keyterms.py).
export type AsrScore = {
  cases: number;
  words: number;
  wer: number | null;
  entities: number;
  entity_accuracy: number | null;
};

export type KeytermSuggestion = {
  term: string;
  count: number;
  in_prompt: boolean;
  examples?: { call_id: string; turn: number; said: string; heard: string }[];
};

export type AgentAsr = {
  keyterms: string[];
  live: AsrScore;
  second_pass: AsrScore;
  suggestions: KeytermSuggestion[];
};

// ── Tests: eval suites and runs (app/api/evals.py) ───────────────────────────
export type EvalExpectation = {
  tools: { name: string; arguments: Record<string, unknown>; reason?: string }[];
  no_tools: string[];
  never_calls?: { name: string; arguments: Record<string, unknown>; reason?: string }[];
  analysis: Record<string, unknown>;
  max_agent_turns: number | null;
  must_say?: string[];
  never_says: (string | { pattern: string; reason: string })[];
  max_says?: Record<string, number>;
  ends_call: boolean;
};

export type EvalScenario = {
  id: string;
  description: string;
  caller: string;
  variables: Record<string, string>;
  expect: EvalExpectation;
  opens_with?: string;
  lines?: string[];
  interrupt?: { on_turn: number; after_secs: number; line: string } | null;
};

export type EvalSuiteView = {
  yaml: string;
  updated_at: string | null;
  suite?: string;
  runs?: number;
  max_turns?: number;
  scenarios: EvalScenario[];
  error?: string;
};

export type EvalCheck = { name: string; passed: boolean; detail: string };

export type EvalSimulatedCall = {
  scenario: string;
  run: number;
  passed: boolean;
  checks: EvalCheck[];
  ended_by: string;
  agent_turns: number;
  tool_calls: { name: string; arguments: Record<string, unknown>; ok: boolean }[];
  transcript: { role: string; text?: string; data?: Record<string, unknown> }[];
  seconds: number;
  error: string | null;
  /** Voice runs: the saved test call, with its recording and turn log. */
  call_id?: string | null;
};

export type EvalReport = {
  suite: string;
  agent: string;
  model: string;
  pass_rate: number;
  llm_latency: { p50_ms: number | null; p95_ms: number | null };
  scenarios: Record<string, { passed: number; runs: number; avg_agent_turns: number }>;
  runs?: EvalSimulatedCall[];
};

export type EvalDraft = { system_prompt: string; diagnosis: string; changes: string[]; model: string };

export type EvalComparison = {
  verdict: "better" | "same" | "worse";
  pass_rate: { before: number | null; after: number | null };
  scenarios: { scenario: string; before: number | null; after: number }[];
  worse: string[];
  /** Scenarios that dipped while the draft passed more overall, and their pass rates when run again on both prompts. */
  rechecked?: Record<string, { before: number | null; after: number | null }>;
};

export type EvalRun = {
  id: string;
  agent_id: string;
  agent_version: number;
  kind: "suite" | "candidate";
  mode?: "text" | "voice";
  status: "running" | "done" | "failed" | "interrupted";
  progress: { done: number; passed: number; total: number };
  runs: number;
  only?: string[] | null;
  started_at: string;
  finished_at?: string;
  pass_rate?: number;
  report?: EvalReport;
  error?: string;
  /** Candidate runs: a draft prompt tested on the baseline run's scenarios. */
  phase?: "drafting" | "testing" | "rechecking";
  baseline_run_id?: string;
  candidate?: EvalDraft;
  comparison?: EvalComparison;
  applied_version?: number;
};

export type AgentEvals = {
  suite: EvalSuiteView | null;
  templates: string[];
  runs: EvalRun[];
  llm_ready: boolean;
  voice: { blocker: string | null; caller_voice: "azure" | "openai" | null };
};
