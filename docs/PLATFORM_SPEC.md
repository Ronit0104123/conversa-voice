# Conversa platform spec (build contract)

Conversa is a **platform for building voice agents**: pick the speech-to-text,
LLM and text-to-speech providers, write the prompt, tune interruptions and
turn-taking, attach tools (webhooks), test-call the agent in the browser, and
review every call (transcript, latency per stage, cost). It is general-purpose
— **nothing clinical/healthcare-specific remains anywhere** (no patients,
appointments, scheduler, clinic.yaml, HIPAA copy).

This document is the contract shared by every part of the build. The agent
config schema is code: `backend/app/agents/schema.py` (`AgentConfig`) — read it;
do not redefine it.

---

## 1. Data model (PostgreSQL via SQLAlchemy async, JSONB documents)

Keep `backend/app/core/store.py` engine/init/warm_pool/close_db/advisory-lock code.

| Table | Columns |
|---|---|
| `agents` | `id` (str uuid hex or slug, PK), `name` (str), `description` (str), `config` (JSONDoc — `AgentConfig.model_dump()`), `version` (int, starts 1), `is_public` (bool — anyone may start a web call; only the demo agent), `phone_numbers` (JSONDoc list[str], E.164-ish; inbound phone calls to these numbers use this agent), `archived` (bool), `created_at`, `updated_at` |
| `agent_versions` | `id` (int autoinc PK), `agent_id` (indexed), `version` (int), `config` (JSONDoc), `created_at`. Unique (agent_id, version). |
| `calls` | existing columns **plus** `agent_id` (str, indexed, nullable) and `agent_version` (int, nullable). Drop the `patient_id` mapping from the model (leave the DB column; harmless). |
| `leads` | unchanged (website "book a demo" form). |

Migration on startup (idempotent, under the advisory lock): drop tables
`appointments` and `patients` if they exist; add new columns; seed the demo
agent (id `"demo"`, `is_public=True`) if missing.

Every save of an agent's config bumps `version` and inserts an `agent_versions` row.

### Repository interface (used by the runtime — must exist exactly)

`backend/app/agents/repo.py`:

```python
@dataclass
class AgentRecord:
    id: str; name: str; description: str; config: AgentConfig; version: int
    is_public: bool; phone_numbers: list[str]; archived: bool
    created_at: datetime; updated_at: datetime

class AgentRepo:
    async def get(agent_id: str) -> AgentRecord | None          # archived included
    async def by_phone_number(number: str) -> AgentRecord | None  # match on last 10 digits, not archived
    async def list(include_archived: bool = False) -> list[AgentRecord]
    async def create(name, description="", config: AgentConfig | None = None, is_public=False, phone_numbers=None, agent_id=None) -> AgentRecord
    async def update(agent_id, *, name=None, description=None, config: AgentConfig | None = None, is_public=None, phone_numbers=None, archived=None) -> AgentRecord | None   # config change → version+1 + agent_versions row
    async def versions(agent_id) -> list[dict]   # [{version, created_at}] newest first
    async def get_version(agent_id, version) -> AgentConfig | None
    async def delete(agent_id) -> bool          # hard delete agent + versions (not calls)
```

`CallRepo` (store.py) gains `recent(limit, agent_id=None)` filtering, and stats helpers accept `agent_id`.

---

## 2. Templates (`backend/app/agents/templates.py`)

`TEMPLATES: list[dict]` each `{id, name, description, category, config: AgentConfig}`. General-purpose, **no healthcare**:

1. `blank` — Blank agent.
2. `customer_support` — support agent for a fictional SaaS/e-commerce brand, with a sample `knowledge` FAQ block.
3. `appointment_booking` — booking for a fictional salon/consultancy, using **webhook tools** that point at the built-in demo tool endpoints (§3.4): `check_availability`, `book_appointment`.
4. `lead_qualification` — collects name, company, need, budget, timeline; a `save_lead` webhook tool → demo endpoint.
5. `restaurant_reservations` — reservations for a fictional restaurant (date, time, party size, name) via the demo tools.

The seeded **demo agent** (id `demo`, `is_public=True`, name "Conversa demo") is the one the landing page talks to: a friendly agent "Ava" that explains what Conversa does (build voice agents, choose STT/LLM/TTS, interruption tuning, tools, call logs) and can **book a demo slot** using the demo tools (so visitors see tool calling live). Keep its prompt short and voice-friendly.

Default stack for templates/demo = current free stack: STT `deepgram_flux` (flux-general-en), LLM `ollama` (gpt-oss:120b-cloud, reasoning low), TTS `sarvam` (bulbul:v3, voice "priya", en-IN).

---

## 3. HTTP API (FastAPI router mounted on the Pipecat runner app, prefix `/api`)

Auth: **admin token** — `Authorization: Bearer <ADMIN_TOKEN>` (env). When `ADMIN_TOKEN` is unset, only requests from 127.0.0.1/::1 are allowed (local dev). Reuse `require_admin` in routes.py. Endpoints marked 🔒 require it.

### 3.1 Public
- `GET /api/health` → `{"status":"ok"}`
- `GET /api/public/demo` → `{"agent_id":"demo","name":..., "agent_name":..., "stack": {"stt": {...}, "llm": {...}, "tts": {...}}}` (no prompt; for the landing page)
- `POST /api/leads` (unchanged, emails via mailer)

### 3.2 Catalog & templates 🔒
- `GET /api/catalog` →
```json
{"stt": [ProviderEntry], "llm": [ProviderEntry], "tts": [ProviderEntry]}
ProviderEntry = {"id": "deepgram_flux", "label": "Deepgram Flux", "key_present": true,
  "free_tier": "…short note…", "latency": "…short note…", "notes": "…",
  "models": [{"id": "flux-general-en", "label": "Flux (English)"}],
  "voices": [{"id": "priya", "label": "Priya", "language": "en-IN", "gender": "female"}],   // TTS only
  "languages": ["en", "en-IN", "hi-IN", ...],
  "default_model": "…", "default_voice": "…",
  "owns_turn_detection": true}   // STT only: true for deepgram_flux
```
  Built from `config/models.yaml` defaults + a curated list in `backend/app/agents/catalog.py`. Sarvam v3 voices: aditya, ritu, priya, neha, rahul, pooja, rohan, simran, kavya, amit, dev, ishita, shreya, ratan, varun, manan, sumit, roopa, kabir, aayan, shubh, ashutosh, advait, amelia, sophia. Deepgram Flux TTS voices: flux-heather-en, flux-alexis-en. Deepgram Aura-2 (examples): aura-2-thalia-en, aura-2-helena-en, aura-2-andromeda-en, aura-2-apollo-en, aura-2-asteria-en, aura-2-athena-en, aura-2-luna-en, aura-2-orion-en, aura-2-hermes-en, aura-2-harmonia-en. Cartesia/ElevenLabs/Inworld: voice is a free-text id (give one default each from models.yaml).
- `GET /api/templates` → `{"templates": [{id, name, description, category, config}]}`

### 3.3 Agents 🔒
- `GET /api/agents` → `{"agents": [AgentSummary]}` where `AgentSummary = {id, name, description, version, is_public, phone_numbers, archived, updated_at, created_at, stack: {"stt": "deepgram_flux", "llm": "ollama:gpt-oss:120b-cloud", "tts": "sarvam:priya"}, calls: int}`
- `POST /api/agents` body `{name, description?, template_id?, config?}` → 201 `AgentDetail`. `config` wins over template; default template `blank`.
- `GET /api/agents/{id}` → `AgentDetail = AgentSummary + {"config": AgentConfig}`; 404 if missing.
- `PUT /api/agents/{id}` body any of `{name, description, config, is_public, phone_numbers, archived}` → `AgentDetail`. Invalid config → 422 with pydantic errors. The `demo` agent cannot be deleted (409) but can be edited.
- `DELETE /api/agents/{id}` → `{"ok": true}`
- `POST /api/agents/{id}/duplicate` → 201 `AgentDetail` (name + " (copy)", is_public false, no phone numbers)
- `GET /api/agents/{id}/versions` → `{"versions": [{version, created_at}]}`; `GET /api/agents/{id}/versions/{v}` → `{"version": v, "config": {...}}`
- `GET /api/agents/{id}/prompt` → `{"system_prompt": "<fully rendered prompt the LLM sees>", "first_message": "<rendered>", "variables": ["name", ...]}` — uses `app.agents.prompting.render_system_prompt` (runtime-owned, §4).

### 3.4 Built-in demo tools (public; used by templates & the demo agent)
In-memory, per-process, deterministic. Request body is the webhook body (§ WebhookTool docstring).
- `POST /api/demo-tools/check_availability` args `{date?: "YYYY-MM-DD", time_of_day?: "morning"|"afternoon"|"evening"|"any"}` → `{"slots": [{"slot_id", "starts_at" (ISO), "spoken": "Tuesday, October 14 at 10 AM"}]}` (2 slots, weekdays 9–18, skip booked)
- `POST /api/demo-tools/book_appointment` args `{slot_id, name, phone?, purpose?}` → `{"booked": true, "confirmation": "CNV-1234", "spoken": ...}` or `{"error": "slot_taken"}`
- `POST /api/demo-tools/save_lead` args `{name, company?, need?, budget?, timeline?, email?, phone?}` → `{"saved": true}` (store via LeadRepo with message = JSON summary)
- `POST /api/demo-tools/reserve_table` args `{date, time, party_size, name}` → `{"reserved": true, "confirmation": ...}`

### 3.5 Calls 🔒
- `GET /api/calls?agent_id=&limit=50` → `{"calls": [CallSummary]}`; `CallSummary = {id, agent_id, agent_name, agent_version, started_at, ended_at, channel, caller_number, outcome, stages: [code], duration_secs, turn_count, latency_p50_ms, latency_p95_ms, estimated_cost_usd, stack}`
- `GET /api/calls/{id}` → `{"call": CallSummary, "stages": [{code, at, ...}], "transcript": [{id, role, text, data, interrupted, created_at}], "latency": {"user_to_bot": p50, "stt_ttfb": ..., "llm_ttfb": ..., "tts_ttfb": ...}, "turn_latencies_ms": [...], "usage": {...}}`
- `GET /api/stats?agent_id=` → `{total_calls, calls_today, outcomes: {}, median_latency_ms, avg_duration_secs, total_cost_usd, agents: int, leads: int}`
- Remove `/api/sessions*`, `/api/appointments`. Keep `/api/config` public but generic: `{"stack": stack_summary(), "features": {...}}`.

Outcomes (generic): `completed` (agent/caller ended normally), `tool_used` (≥1 webhook tool succeeded), `transferred` (reserved), `abandoned` (no caller turns), `idle_timeout`, `time_limit`, `error`.

---

## 4. Runtime (one generic bot for every agent)

- `/start` (Pipecat runner) request: `{"transport": "webrtc", "enableDefaultIceServers": true, "body": {"agent_id": "demo", "variables": {"name": "Ronit"}, "admin_token": "<token, for non-public agents>"}}`.
- `bot()` resolves the agent: web → `body.agent_id` (default `"demo"`); phone → `AgentRepo.by_phone_number(call_data.to_number)` (fallback demo). Non-public agents on **web** require `body.admin_token == ADMIN_TOKEN` (or ADMIN_TOKEN unset); otherwise the call is refused (speak "This agent isn't available." and end, or just end). Archived agents are refused.
- Build services from `AgentConfig` (`app/services.py`): merge `config/models.yaml` provider defaults with the agent's overrides (model, voice, language, speed, keyterms, eot params…). Missing API key → fall back to the mock provider only when `PROVIDER_MODE=auto` (current behaviour), and record it in `call.stack`.
- Prompt (`app/agents/prompting.py`): `render_system_prompt(config, variables, now)` = rendered `system_prompt` + (if `voice_style_rules`) short speech rules + date/time context (today, weekday, next 14 days ISO calendar in `timezone`) + `knowledge` section + tool usage hints. Built-in variables: `agent_name`, `today`, `now`. `render_first_message(config, variables)`.
- Turn-taking (`app/agents/turns.py`): pure function `build_turn_params(cfg: TurnTakingConfig, stt_owns_turns: bool) -> (UserTurnStrategies | None, list[mute strategies], VADParams)`; mapping:
  - end_of_turn auto→ stt if stt_owns_turns else smart_turn; `stt` with non-Flux STT → smart_turn.
  - stt (Flux): `ExternalUserTurnStrategies(enable_interruptions=interruptions_enabled)`; Flux settings get `eot_threshold`, `eot_timeout_ms`.
  - smart_turn: stop=`[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=LocalSmartTurnAnalyzerV3())]`.
  - silence: stop=`[SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=silence_timeout_secs)]`.
  - start (non-external): `interruption_min_words >= 2` → `[MinWordsUserTurnStartStrategy(min_words=n, enable_interruptions=...)]`, else `[VADUserTurnStartStrategy(enable_interruptions=...), TranscriptionUserTurnStartStrategy(enable_interruptions=...)]`. For Flux with min_words ≥ 2, use start=`[MinWordsUserTurnStartStrategy(...)]`, stop=`[ExternalUserTurnStopStrategy()]` — verify it works in a real call, else document the limitation and fall back.
  - mute: `mute_during_first_message` → `MuteUntilFirstBotCompleteUserMuteStrategy()`; `mute_during_tool_calls` → `FunctionCallUserMuteStrategy()`.
  - VAD: `SileroVADAnalyzer(params=VADParams(confidence, start_secs, stop_secs))`.
- Tools (`app/agent/tools.py` rewritten, generic): built-in `end_call(farewell)` (when `call.end_call_enabled`; keep the closing-signal guard), plus one function per enabled `WebhookTool` (pipecat `FunctionSchema` + `llm.register_function`), executed with httpx (timeout, headers, JSON body per WebhookTool docstring), result returned to the LLM; optional `speak_on_start`. Each tool call adds an action card (RTVI server message `{"type":"action","kind":"tool","title":name,"detail":short}`) and a transcript `tool` line; never send raw arguments/results to the browser beyond a short detail. All clinical tools and guards are removed.
- Keep: CallRecord (+ `agent_id`, `agent_version`), CallWriter, metrics observers, SpeechSanitizer (reply limiter driven by `call.max_reply_words` / `call.one_question_per_turn`), TranscriptFilter, auto-hangup after mutual goodbye (only when end_call_enabled), idle check-ins + max duration from `CallConfig`, RECORD_CALLS recorder, LLM warmup, fixed first message via TTSSpeakFrame (`assistant_first`) or wait (`user_first`).
- Post-call webhook: after `record.finish()`, if `webhooks.post_call_url`, POST `{"event": "call.ended", "call": <CallSummary>, "transcript": [...], "stages": [...], "metrics": {...}, "usage": {...}, "variables": {...}}` (timeout 10 s, errors logged, never raised).
- RTVI on client ready: send `{"type":"session","session_id":..., "agent": {"id","name","version"}, "stack": {...actual providers/models used...}}`.

---

## 5. Frontend (Next.js 16 app router, Tailwind v4, white/clean, not "AI-looking")

**Next.js 16 has breaking changes — read the relevant guides in `frontend/node_modules/next/dist/docs/` before writing code** (e.g. dynamic route `params` is a Promise). Light mode only (existing globals). Keep Inter font, existing utility classes in `globals.css` (`btn`, `btn-brand`, `btn-ghost`, `card`, `chip`, `container-x`, `eyebrow`, `h-section`, `lead`, color tokens `ink`, `ink-2`, `muted`, `faint`, `line`, `line-2`, `wash`, `brand-*`, `coral-500`).

### Routes
- `/` — marketing landing for the **voice-agent platform** (§5.1).
- `/studio` — sign-in (admin token, stored in localStorage `conversa-admin-token`) then agent list + "New agent" (choose template) + stats.
- `/studio/agents/[id]` — agent editor (§5.2) with a test-call panel.
- `/studio/calls` — call log across agents (filter by agent), transcript + stages + per-stage latency + usage/cost for the selected call. `/studio/calls?agent=<id>` filters.
- `/dashboard` — redirect to `/studio`.

### 5.1 Landing (rewrite, general-purpose)
Sections: Nav (Product, How it works, Providers, FAQ, "Open Studio" → /studio, "Book a demo"), Hero with the **live demo** (talks to `demo` agent; suggestions like "Ask what Conversa does", "Book a demo slot", "Try interrupting her"), "Build any voice agent" capabilities (pick STT/LLM/TTS; interruption & turn-taking controls; tools/webhooks; prompt + variables; test in the browser; call logs with per-stage latency and cost; phone numbers), How it works (Configure → Test → Deploy), Providers grid (Deepgram, Sarvam, Groq, OpenAI, Anthropic, Google, Cartesia, ElevenLabs, Ollama — text chips, no logos needed), Use cases (support, booking, lead qualification, reservations, surveys, reminders), Pricing → custom ("Book a demo"), FAQ (general), Book-a-demo form (existing DemoCta, generic copy), Footer. Remove: Problem/ROI/Safety/CallReplay clinical content (delete or rewrite generically). No healthcare words anywhere.

### 5.2 Agent editor (`/studio/agents/[id]`)
Left: section nav; center: forms; right (sticky on desktop, below on mobile): **Test call** panel (live call with this agent: transcript, action cards, per-turn latency chips; passes `agent_id` + `admin_token` in `/start` body; button "Save & test" if unsaved). Top bar: name (editable), version badge, unsaved indicator, Save, Duplicate, Delete, "Calls" link.
Sections:
1. **Agent** — agent_name, system_prompt (large textarea, monospace optional, shows detected {{variables}}), first_message + first_message_mode (radio), variables (key/value rows with defaults), knowledge (textarea), voice_style_rules (toggle), timezone.
2. **Voice & models** — three cards STT / LLM / TTS: provider select (from catalog; show key_present badge "Key missing — will use mock" when false; latency/free-tier notes), model select (from catalog, or free text), language, STT keyterms (chips input), LLM temperature (slider), max_tokens, reasoning_effort, TTS voice (select from catalog voices or free text), speed slider.
3. **Turn-taking & interruptions** — interruptions_enabled toggle, interruption_min_words (0–5 stepper with helper text), mute_during_first_message, mute_during_tool_calls, end_of_turn (segmented: Auto / STT / Smart Turn / Silence, with explanation; disable "STT" when provider lacks owns_turn_detection), silence_timeout_secs (only for silence), eot_threshold + eot_timeout_ms (only when STT mode is effective), VAD advanced (collapsible): confidence, start_secs, stop_secs.
4. **Call behaviour** — idle_timeout_secs, idle_prompt, max_idle_checks, idle_goodbye, max_duration_secs, max_duration_message, end_call_enabled, max_reply_words, one_question_per_turn.
5. **Tools** — list of webhook tools: add/edit/remove; fields name, description, parameters (simple param-row editor: name, type string/number/boolean/integer, description, required → builds JSON Schema; plus "Edit JSON" toggle), url, method, headers (k/v), timeout, speak_on_start, enabled. Built-in end_call shown as a non-removable row reflecting `call.end_call_enabled`. A "Use demo tools" helper that inserts the built-in demo tool definitions (URLs = `${API_URL}/api/demo-tools/...`).
6. **Webhooks & deploy** — post_call_url + headers; phone_numbers (list); is_public toggle (warn); "Rendered prompt" preview (GET /prompt); version history (list; view a version's JSON read-only).
Validation errors from PUT (422) displayed inline/at top.

### Shared frontend pieces
- `src/lib/api.ts` — typed client: `getToken/setToken/clearToken`, `api<T>(path, {method, body})` adding the bearer token, throwing `Unauthorized` on 401; TS types mirroring §3 and `AgentConfig` (`src/lib/types.ts`).
- `src/components/voice/*` — make `LiveCall` reusable: props `{agentId?: string; adminToken?: string; variables?: Record<string,string>; compact?: boolean; suggestions?: {label: string; say: string}[]; onCallEnded?: (callId: string) => void}`; start body `{agent_id, variables, admin_token}`; remove clinical SUGGESTIONS default (generic ones). `LiveDemo` (landing) keeps its secure-context guard and renders `LiveCall` with `agentId="demo"`.

---

## 6. Ownership (parallel build — touch only your files)

| Stream | Owns |
|---|---|
| **A. Backend data & API** | `backend/app/core/store.py`, `backend/app/agents/repo.py`, `backend/app/agents/templates.py`, `backend/app/agents/catalog.py`, `backend/app/api/routes.py`, `backend/app/api/demo_tools.py`, delete `backend/app/clinic/`, `backend/config/clinic.yaml`; tests `backend/tests/test_api.py`, `test_agents_repo.py`, `test_demo_tools.py`; `backend/scripts/smoke_test.py` |
| **B. Backend runtime** | `backend/app/bot.py`, `backend/app/services.py`, `backend/app/agents/prompting.py`, `backend/app/agents/turns.py`, `backend/app/agent/*` (tools.py, state.py, sanitizer.py, prompts.py → delete or thin re-export), `backend/app/core/call_record.py`, `backend/app/observers/metrics.py`, `backend/app/mock/*`, `backend/app/config.py` (remove ClinicConfig/get_clinic_config), `backend/config/models.yaml`, `backend/config/app.yaml`; tests `test_agent_tools.py`, `test_turns.py`, `test_prompting.py`, `test_sanitizer.py`, `test_services.py`, `test_call_record.py` |
| **C. Frontend Studio** | `frontend/src/app/studio/**`, `frontend/src/app/dashboard/**` (→ redirect), `frontend/src/components/studio/**`, `frontend/src/components/voice/**`, `frontend/src/lib/api.ts`, `frontend/src/lib/types.ts`, delete `frontend/src/components/dashboard/` |
| **D. Landing & docs** | `frontend/src/app/page.tsx`, `frontend/src/app/layout.tsx` (metadata only), `frontend/src/components/landing/**`, `README.md`, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, delete `docs/HIPAA.md`, `docs/GO_TO_MARKET.md`; rewrite `docs/PRODUCT_BRIEF.md` for the platform |

`backend/app/agents/schema.py` and this spec are fixed inputs (only the lead edits them).
