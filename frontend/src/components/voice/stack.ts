/**
 * Turn the different stack shapes the backend sends into one display form.
 *
 * Shapes seen in the wild:
 *  - agent summaries: {stt: "deepgram_flux", llm: "ollama:gpt-oss:120b-cloud", tts: "sarvam:priya"}
 *  - RTVI "session" / /api/config: {stt: {provider, model, mode, voice?}, ...}
 *  - call records: {mode, stt, stt_model, llm, llm_model, tts, tts_model}
 */
export type StackPart = { provider: string; detail: string | null; mock: boolean };
export type Stack = { stt: StackPart | null; llm: StackPart | null; tts: StackPart | null };

const SERVICES = ["stt", "llm", "tts"] as const;
export type Service = (typeof SERVICES)[number];

function str(v: unknown): string | null {
  return typeof v === "string" && v.trim() ? v.trim() : typeof v === "number" ? String(v) : null;
}

function part(raw: Record<string, unknown>, service: Service): StackPart | null {
  const value = raw[service];
  if (typeof value === "string") {
    const [provider, ...rest] = value.split(":");
    const detail = str(raw[`${service}_model`]) ?? str(raw[`${service}_voice`]) ?? (rest.length ? rest.join(":") : null);
    // Call records name the mock provider explicitly when a key was missing.
    return { provider, detail, mock: provider === "mock" };
  }
  if (value && typeof value === "object") {
    const o = value as Record<string, unknown>;
    const provider = str(o.provider) ?? str(o.configured_provider) ?? "unknown";
    const detail = [str(o.model), str(o.voice)].filter(Boolean).join(" · ") || null;
    return { provider, detail, mock: provider === "mock" || o.mode === "mock" };
  }
  return null;
}

export function normalizeStack(raw: unknown): Stack | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const stack = { stt: part(r, "stt"), llm: part(r, "llm"), tts: part(r, "tts") };
  return stack.stt || stack.llm || stack.tts ? stack : null;
}

export function stackServices(stack: Stack): { service: Service; part: StackPart }[] {
  return SERVICES.flatMap((service) => (stack[service] ? [{ service, part: stack[service]! }] : []));
}

export const SERVICE_LABEL: Record<Service, string> = { stt: "STT", llm: "LLM", tts: "TTS" };
