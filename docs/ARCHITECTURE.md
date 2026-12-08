# Architecture

_Last reviewed 2026-12-08. How the pieces fit._

## 1. Overview

Conversa has one idea at its centre: **an agent is a document, not code.**
`AgentConfig` ([backend/app/agents/schema.py](../backend/app/agents/schema.py))
describes everything about a voice agent: persona and prompt, the STT / LLM / TTS
choice, turn-taking, call rules, webhook tools and the post-call webhook. The
Studio edits it, the API validates and versions it, and a single generic
runtime turns it into a Pipecat pipeline at the start of every call.

```mermaid
flowchart LR
  Studio["Studio (/studio)"] -- "PUT /api/agents/{id}" --> API
  API["FastAPI /api/*"] --> DB[("MongoDB<br/>agents · agent_versions<br/>calls · copilot_chats")]
  Copilot["Studio Copilot (LLM + tools)"] -- "create / update agents" --> API
  Browser["Browser (WebRTC)"] -- "/start {agent_id, variables}" --> Runner
  Phone["Twilio (media WS)"] -- "/ws (to_number)" --> Runner
  Runner["Pipecat runner :7860"] --> Bot["bot(): resolve agent"]
  Bot -- "AgentRepo.get / by_phone_number" --> DB
  Bot --> Pipeline["Per-call pipeline<br/>built from AgentConfig"]
  Pipeline -- "webhook tools" --> YourAPI["Your APIs"]
  Pipeline -- "CallRecord" --> DB
  Pipeline -- "post-call webhook" --> YourAPI
  Dialer["Campaign dialer"] -- "place call" --> Twilio["Twilio REST"]
  Twilio -- "status callback" --> API
  Dialer -- "claim contacts" --> DB
```

**One process, one port.** `app/server.py` mounts the REST API on the Pipecat
runner's FastAPI app, so WebRTC signalling (`/start`), phone media streams
(`/ws`) and `/api/*` share `:7860`. `app/api/main.py` is a standalone API app
for tests and split deployments.

## 2. From agent config to a running call

1. **Resolve the agent.** Web calls use `body.agent_id` (default `demo`); phone
   calls look up the dialled number with `AgentRepo.by_phone_number` (last 10
   digits), falling back to the demo agent. Archived agents are refused; a
   non-public agent on the web requires `body.admin_token == ADMIN_TOKEN`. A
   refused call speaks a short message and ends.
2. **Build services** (`app/services.py`). For each stage, the provider's
   defaults from `config/models.yaml` are merged with the agent's overrides
   (model, voice, language, speed, keyterms, Flux end-of-turn settings…). With
   `PROVIDER_MODE=auto`, a provider whose key is missing is replaced by a mock,
   and the substitution is recorded in `call.stack`.
3. **Render the prompt** (`app/agents/prompting.py`). System prompt =
   the agent's instructions with `{{variables}}` filled (built-ins
   `agent_name`, `today`, `now` < agent defaults < per-call `variables`) +
   optional voice style rules + date context (today and a 14-day ISO calendar
   in the agent's timezone) + the knowledge block + one line per tool.
4. **Map turn-taking** (`app/agents/turns.py`, §4) into Pipecat user-turn
   strategies, mute strategies and Silero VAD parameters.
5. **Register tools** (`app/agent/tools.py`): the built-in `end_call` (when
   `call.end_call_enabled`) and one function per enabled `WebhookTool`.
6. **Run the pipeline**, then write the call record and fire the post-call webhook.

```
transport.input
  → STT                         (Deepgram Flux / Nova-3 / Sarvam / mock)
  → TranscriptFilter            drops noise-only transcripts ("uh", "3.")
  → user aggregator             VAD + turn strategies + mute strategies + idle check-ins
  → LLM (+ tools)               Ollama / Groq / OpenAI / Anthropic / Google / mock
  → SpeechSanitizer             never speaks leaked tool JSON; enforces max_reply_words
                                and one_question_per_turn
  → TTS                         Sarvam / Deepgram Aura-2 / Flux TTS / Cartesia / ElevenLabs / Inworld / mock
  → transport.output
  → [recorder]                  only with RECORD_CALLS
  → assistant aggregator
```

Around the pipeline:

- **First message**: `assistant_first` speaks the rendered `first_message` with
  a `TTSSpeakFrame` (no LLM round trip) while a 1-token request warms the LLM;
  `user_first` waits for the caller.
- **Call rules** from `CallConfig`: idle check-ins (`idle_timeout_secs`,
  `idle_prompt`, `max_idle_checks`, then `idle_goodbye`), a hard
  `max_duration_secs`, and automatic hang-up after a mutual goodbye when
  `end_call_enabled`.
- **RTVI** carries transcripts, speaking state and our own server messages to
  the browser: `session` (call id, agent id/name/version, the providers actually
  used), `action` cards for tool calls, and per-turn `metric`s. Function-call
  reporting sends names only; tool arguments and results stay on the server.
- **Metrics observers** collect STT / LLM / TTS time-to-first-byte,
  voice-to-voice latency per turn, token and character usage, and an estimated
  cost from `config/pricing.yaml` (only providers with a verified rate get a cost).

### Webhook tools

When the LLM calls a webhook tool, the runtime POSTs (or, for `GET` tools,
sends the arguments as query parameters):

```json
{"tool": "check_availability",
 "arguments": {"date": "2026-10-14", "time_of_day": "afternoon"},
 "call": {"id": "…", "agent_id": "…", "variables": {"customer_name": "Ronit"}}}
```

with the tool's headers and timeout. A JSON response body is handed to the LLM
as the result; a non-JSON body is wrapped as `{"result": "<text>"}`; failures
return an error object so the model can apologise or retry. `speak_on_start` is
spoken while the request runs. The caller is muted during tool calls when
`mute_during_tool_calls` is on.

A tool with `min_agent_turns: n` is refused, without calling the webhook, until
the agent has spoken n times (the greeting counts). The model gets a
`too_early` error telling it to explain first and wait for an answer. Each
tool call is kept on the transcript with its arguments, which post-call
analysis reads. Admins see the arguments; read-only viewers don't.

Built-in demo endpoints (`/api/demo-tools/check_availability`,
`book_appointment`, `save_lead`, `reserve_table`, `update_order`) back the
templates and the demo agent, so tool calling works before you have your own
API. They are in-memory and deterministic, one module per domain under
`app/api/demo_tools/`.

### Post-call webhook

After the call record is saved, if `webhooks.post_call_url` is set:

```json
{"event": "call.ended", "call": {CallSummary}, "transcript": [...],
 "stages": [...], "metrics": {...}, "usage": {...}, "variables": {...},
 "analysis": {...}}
```

Timeout 10 s; errors are logged and never affect the call.

## 3. Data model

MongoDB (Atlas) through PyMongo's native async client. Each collection holds
documents shaped like the thing they store, so a call's transcript, stages and
metrics live inside one call document.

| Collection | Fields | Notes |
|---|---|---|
| `agents` | `_id`, `name`, `description`, `config` (`AgentConfig`), `version`, `is_public`, `phone_numbers`, `phone_keys` (indexed, last 10 digits), `archived`, `created_at`, `updated_at` | A config change bumps `version` atomically (`$inc`). Only the seeded `demo` agent is public. |
| `agent_versions` | `agent_id`, `version`, `config`, `created_at` | Immutable copy of each saved config; unique index on (`agent_id`, `version`). |
| `copilot_chats` | `_id` (the agent id), `messages` (`role`, `content`, `actions`, `at`), `updated_at` | The Copilot's saved conversation about one agent, capped at 200 messages; deleted with the agent or when the user clears it. |
| `calls` | `_id`, `agent_id`, `agent_version`, `started_at`, `ended_at`, `duration_secs`, `channel`, `caller_number`, `outcome`, `stages`, `transcript`, `turn_count`, `metrics`, `usage`, `stack`, `analysis`, `campaign_id`, `contact_id` | One document per call: created at start (upsert), checkpointed (coalesced), finalised at the end. Indexed by `started_at` and (`agent_id`, `started_at`). |
| `campaigns` | `_id`, `name`, `agent_id`, `status`, `settings` (call window, retry policy, concurrency, calls per minute, caller ID), `created_at`, `started_at`, `finished_at` | Status changes are conditional updates (`transition`), so two requests can't both start or cancel a campaign. |
| `campaign_contacts` | `campaign_id`, `row`, `phone` (E.164), `variables`, `status`, `attempts`, `next_attempt_at`, `lease_until`, `provider_call_id`, `last_result`, `outcome`, `analysis`, `summary`, `call_ids` | Unique on (`campaign_id`, `phone`). Indexed for the dialer's claim query and the lease sweep. |
| `meta` | `_id: "benchmark"` | The last provider benchmark run, so it survives restarts. |

**Stages** are ordered codes with timestamps (`connected`, tool calls,
`idle_check`, `ended_by_agent`, `error`…). **Outcomes** are generic:
`completed`, `tool_used`, `transferred` (reserved), `abandoned` (no caller
turns), `idle_timeout`, `time_limit`, `error`.

Startup (idempotent): create indexes and seed the `demo` agent if missing.
Tests run against a throwaway database on the same cluster, dropped after each run.

## 4. Turn-taking mapping

`build_turn_params(cfg, stt_owns_turns)` in `app/agents/turns.py` is a pure
function from `TurnTakingConfig` to Pipecat 1.12 objects:

| Setting | Pipecat |
|---|---|
| `end_of_turn: auto` | `stt` when the STT detects turns itself (Deepgram Flux), else `smart_turn` |
| `end_of_turn: stt` (Flux) | `ExternalUserTurnStrategies(enable_interruptions=…)`; Flux gets `eot_threshold` and `eot_timeout_ms`. With a non-Flux STT it falls back to `smart_turn`. |
| `end_of_turn: smart_turn` | stop = `TurnAnalyzerUserTurnStopStrategy(LocalSmartTurnAnalyzerV3())` (bundled ONNX model, CPU) |
| `end_of_turn: silence` | stop = `SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=silence_timeout_secs)` |
| `interruption_min_words ≥ 2` | start = `MinWordsUserTurnStartStrategy(min_words=n)`; on Flux, stop = `ExternalUserTurnStopStrategy()` |
| `interruption_min_words` 0/1 | start = `VADUserTurnStartStrategy` + `TranscriptionUserTurnStartStrategy` |
| `interruptions_enabled: false` | `enable_interruptions=False` on the start strategies: the caller is still heard and answered, but never cuts the agent off |
| `mute_during_first_message` | `MuteUntilFirstBotCompleteUserMuteStrategy` (only when the agent speaks first) |
| `mute_during_tool_calls` | `FunctionCallUserMuteStrategy` |
| `vad_confidence`, `vad_start_secs`, `vad_stop_secs` | `SileroVADAnalyzer(params=VADParams(…))` |

**Known limitation (Flux + min words):** Flux sends no interim transcripts,
only the final one at its end of turn, so words can only be counted then. With
Flux and `interruption_min_words ≥ 2`, the agent is interrupted when the caller
finishes a sentence of at least N words, not mid-sentence. Backchannels still
never interrupt. With Smart Turn or silence mode, interim transcripts make the
interruption happen mid-sentence.

## 5. HTTP API

All under `/api`. 🔒 = `Authorization: Bearer <ADMIN_TOKEN>` (with
`ADMIN_TOKEN` unset, only 127.0.0.1 / ::1 may call these). 👁 = readable by
anyone when `PUBLIC_STUDIO=1`, otherwise 🔒. Every write stays 🔒.

| Endpoint | |
|---|---|
| `GET /health` | liveness |
| `GET /public/demo` | demo agent name and stack, for the landing page (no prompt) |
| `GET /config` | generic stack summary and feature flags |
| `GET /public/studio` | whether the Studio is browsable read-only, and whether the caller is admin |
| `GET /public/catalog`, `GET /public/templates` | the provider catalog and starter templates, for the landing page |
| `GET /public/latency` | per-stage latency medians over recent calls, plus the latest call's per-turn times (numbers only) |
| `GET/POST /public/benchmark` | read / run the live provider benchmark (LLM first token, TTS and STT round trips); cached, rate-limited |
| `POST /playground/stt`, `/playground/tts`, `/playground/chat` | landing-page playground: one-shot STT, TTS (WAV), streamed chat with the demo agent; rate-limited per IP |
| 🔒 `POST /copilot` | the Studio Copilot: an LLM tool-calling loop that creates and edits agents. With `agent_id` it is scoped to that agent (no other agent can be read, created or edited) and replays that agent's saved chat |
| 🔒 `GET/DELETE /agents/{id}/copilot` | read / clear the Copilot's saved conversation about an agent |
| `POST /demo-tools/*` | built-in sample tool endpoints (public) |
| 👁 `GET /catalog` | providers per stage: models, voices, languages, key present, latency/free-tier notes, `owns_turn_detection` |
| 👁 `GET /templates` | starter agents |
| 👁 `GET/POST /agents`, `GET/PUT/DELETE /agents/{id}`, `POST /agents/{id}/duplicate` | agent CRUD; invalid config → 422 with pydantic errors; `demo` can't be deleted (409) |
| 👁 `GET /agents/{id}/versions[/{v}]` | version history and a version's config |
| 👁 `GET /agents/{id}/prompt` | the fully rendered system prompt, first message and variables |
| 👁 `GET /calls?agent_id=&limit=`, `GET /calls/{id}` | call log; detail adds stages, transcript, latency per stage, per-turn latency and usage |
| 🔒 `POST /calls/{id}/analyze` | re-run post-call analysis on a saved call (after changing the fields) |
| 👁 `GET /stats?agent_id=` | totals, outcomes, median latency, average duration, cost |
| 👁 `GET /campaigns/telephony` | whether this server can place calls, and which settings are missing |
| 👁 `GET /campaigns`, `GET /campaigns/{id}` · 🔒 `POST`, `PUT`, `DELETE` | campaign CRUD with progress stats; settings change only while draft or paused |
| 🔒 `POST /campaigns/{id}/start`, `/pause`, `/cancel` | lifecycle; start checks telephony settings, a caller ID and queued contacts |
| 🔒 `POST /campaigns/{id}/contacts` (multipart) · `DELETE` | import a CSV/XLSX, returning added/rejected rows; remove queued contacts |
| 👁 `GET /campaigns/{id}/contacts?status=&skip=&limit=` | contacts; viewers get masked numbers and no variables or summaries |
| 🔒 `GET /campaigns/{id}/export` | results as CSV (formula-safe) |
| `POST /telephony/twilio/status` | Twilio status callback; rejected without a valid `X-Twilio-Signature` |

The web call itself starts at the runner's `POST /start` with
`{"transport": "webrtc", "body": {"agent_id", "variables", "admin_token"}}`.

## 6. Latency

Measured on real calls from India with the free stack (Deepgram Flux → gpt-oss-120b
on Ollama Cloud → Sarvam Bulbul v3): replies start **about 2 seconds** after the
caller stops speaking. Most of that is the free LLM's time to first token
(roughly 1–1.5 s); Flux end of turn and TTS first audio are a few hundred ms
each. Paid low-latency LLMs (for example Groq's paid tier or Claude Haiku) are
the biggest lever; we expect around 1.2–1.6 s but have not benchmarked it yet.

Lessons from test calls, now defaults:
- A fixed first message via `TTSSpeakFrame` skips an LLM round trip.
- Warming the LLM while the greeting plays removes the first-turn cold start.
- "Holding phrases" during fast tools made turns slower: the tool result
  queues behind the phrase's audio. `speak_on_start` is therefore empty by
  default; use it only for slow APIs.
- Short replies (`max_reply_words`, one question per turn) cut both speaking
  time and barge-in confusion.
- Speculative end of turn on Flux stacked up replies when callers paused
  mid-answer, so it stays off.

Every call stores its real numbers; the Studio's call log shows them per turn.

## 7. Phone calls

1. Expose port 7860 publicly, for example `ngrok http 7860` → `abc.ngrok.app`.
2. `make phone HOST=abc.ngrok.app` (runs the server with `-t twilio -x abc.ngrok.app`).
3. In the Twilio console → your number → Voice → "A call comes in" →
   Webhook `https://abc.ngrok.app/` (HTTP POST).
4. In the Studio, add the number to an agent's phone numbers. Calls to it use
   that agent; unknown numbers reach the demo agent.
5. Set `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` so `end_call` can hang up cleanly.

The pipeline switches to 8 kHz for phone audio. Phone mode restricts the runner
to Twilio, so run a second instance for web calls if you need both.

## 8. Outbound campaigns

A campaign is one agent calling a list of contacts
([backend/app/campaigns/](../backend/app/campaigns/)).

**Import.** `importer.py` reads CSV (delimiter sniffed, BOM stripped) or XLSX,
finds the phone column from the header unless one is named, and normalises
numbers to E.164 (`phones.py`; a bare 10-digit Indian mobile gets +91).
Every other column becomes a variable, with its header turned into a
`snake_case` name, so a sheet with `Customer Name` and `Order ID` fills
`{{customer_name}}` and `{{order_id}}`. Bad rows and duplicates come back as
row-numbered errors; the rest are imported.

**Dialing.** `dialer.py` runs inside the server process (`DIALER=0` turns it
off). Every 5 seconds it:
1. Settles attempts whose lease expired (a call whose callbacks were lost).
2. For each running campaign whose call window is open (`schedule.py`, in the
   campaign's time zone), works out free slots from `max_concurrent_calls` and
   `calls_per_minute`.
3. Claims due contacts one at a time with `find_one_and_update`
   (`queued` → `dialing`, attempts + 1, lease 3 minutes), so two processes can
   never dial the same contact.
4. Places the call through Twilio with inline TwiML: `<Connect><Stream>` to
   `/ws`, with `contact_id`, `attempt` and a signed token as stream parameters.

**The call.** The bot sees `contact_id` in the stream parameters, verifies the
token (HMAC-SHA256 over contact and attempt), loads the contact and runs the
campaign's agent with the contact's variables. A request to `/ws` with a bad
token is refused, so nobody can make the agent read out someone's order by
hand-crafting a stream. On connect the contact moves to `in_call`, and its lease
is extended to the agent's maximum call length.

**Settling.** An attempt ends one of two ways:
- **The bot reports it.** After hang-up, `post_call.after_call` runs analysis
  and settles the contact: `completed` if the caller spoke, `no_conversation`
  otherwise.
- **Twilio reports it.** The status callback reports calls that never
  connected (`no-answer`, `busy`, `failed`).

`policy.decide` turns the result into the contact's next state: completed,
queued for a retry after `retry_after_minutes` (only for results in `retry_on`,
while attempts remain), or failed. Settles are conditional on the attempt
number, so a late or duplicate callback can't overwrite a newer attempt. When
no contacts are left open, the campaign completes.

**Compliance defaults.** The default window is Monday to Saturday, 10 AM to
7 PM, Asia/Kolkata, inside India's 9 AM to 9 PM rule for commercial calls.

## 9. Post-call analysis

An agent's `analysis` config lists fields (`choice`, `text`, `boolean`,
`number`) with a description each, and optionally a headline `outcome_field`.
After the call ([backend/app/analysis/extractor.py](../backend/app/analysis/extractor.py)):

1. The transcript is flattened to `Agent:` / `Caller:` lines plus tool calls
   with their arguments, e.g. `[tool update_order(action=confirm): ok]`.
   Long calls keep their end, which is where the outcome is.
2. One JSON-mode LLM call on the agent's own model returns the fields, and a
   summary if enabled.
3. Every value is coerced against its declared type: choices are matched
   case-insensitively and anything else becomes `null`; "yes" and "haan" become
   `true`; "1,299" becomes 1299. Unknown keys are dropped.

The result is stored on the call, sent in the post-call webhook, and copied to
the campaign contact (`outcome`, `analysis`, `summary`). Analysis never runs
during the call, so it adds no latency, and a failure just leaves it empty.

## 10. Evals

`python -m app.evals <suite.yaml>` ([backend/app/evals/](../backend/app/evals/))
runs text-only conversations between the agent and an LLM playing the
caller. Each scenario is a caller persona, its variables and expectations.
The simulation mirrors the runtime:
- the rendered prompt and first message;
- the real webhook tools (demo endpoints run in-process);
- `say` replies spoken without a second LLM round;
- the `end_call` guard;
- the reply sanitizer.

Checks:
- which tools were called, with which arguments;
- tools that must not be called;
- the post-call analysis values;
- a maximum number of agent turns;
- phrases the agent must never say;
- whether the call ended cleanly.

Each run reports pass rate and LLM latency (p50, p95), and the full report, with
every transcript, goes to `backend/data/evals/`. `--agent-provider` runs the
same suite on another model, for comparing models; `--min-pass-rate` makes it
usable in CI.

Suites: [cod_confirmation.yaml](../backend/evals/cod_confirmation.yaml) (9
scenarios: confirm, cancel, reschedule, address change, wrong person, busy, an
English speaker, "I never ordered this", a caller offering an OTP) and
[lead_qualification.yaml](../backend/evals/lead_qualification.yaml) (5).

## 11. Mock mode

Without keys (or with `PROVIDER_MODE=mock`) every stage has a mock built on the
same Pipecat base classes: scripted STT lines triggered by real VAD, an LLM
that streams a short canned reply saying it is a mock, and a tone TTS. The whole UI, including the Studio's test call,
works end to end, and the browser widget also accepts typed input.

## 12. Not built yet

- Per-organization accounts and roles (today: one admin token).
- Phone carriers beyond Twilio (Exotel, Plivo, Telnyx).
- Answering-machine detection for campaigns (voicemail counts as `no_conversation`).
- A do-not-call list shared across campaigns.
- Warm transfer to a human (`transferred` is reserved).
- Evals that run with audio (STT and TTS in the loop), not just text.
- Per-agent provider keys (keys are deployment-wide today).
