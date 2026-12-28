# Architecture

_Last reviewed 2026-12-10. How the pieces fit._

## 1. Overview

Conversa runs Hinglish voice agents and improves them from their own calls.
Two ideas carry it:

1. **An agent is a document, not code.** `AgentConfig`
   ([backend/app/agents/schema.py](../backend/app/agents/schema.py)) describes
   everything about a voice agent: persona and prompt, voice, turn-taking,
   call rules, webhook tools and the post-call webhook. The Studio edits it,
   the API validates and versions it, and a single generic runtime turns it
   into a Pipecat pipeline at the start of every call.
2. **Every call is evidence for the next version.** Calls are recorded with
   a timed log of every turn (§8, §9). Rules flag the turns that went wrong,
   and a review turns flags into labels (§9). Fixes come from a fast loop
   (prompt drafts judged by the test suite in §11, turn settings replayed on
   recorded calls, keyterms from mishearings). Each fix is a new version,
   and quality numbers are kept per version.

```mermaid
flowchart LR
  Studio["Studio (/studio)"] -- "PUT /api/agents/{id}" --> API
  API["FastAPI /api/*"] --> DB[("MongoDB<br/>agents · agent_versions<br/>calls")]
  Browser["Browser (WebRTC)"] -- "/start {agent_id, variables}" --> Runner
  Phone["Twilio (media WS)"] -- "/ws (to_number)" --> Runner
  Runner["Pipecat runner :7860"] --> Bot["bot(): resolve agent"]
  Bot -- "AgentRepo.get / by_phone_number" --> DB
  Bot --> Pipeline["Per-call pipeline<br/>built from AgentConfig"]
  Pipeline -- "webhook tools" --> YourAPI["Your APIs"]
  Pipeline -- "CallRecord" --> DB
  Pipeline -- "post-call webhook" --> YourAPI
```

**One process, one port.** `app/server.py` mounts the REST API on the Pipecat
runner's FastAPI app, so WebRTC signalling (`/start`), phone media streams
(`/ws`) and `/api/*` share `:7860`. `app/api/main.py` is a standalone API app
for tests and split deployments.

## 2. From agent config to a running call

1. **Resolve the agent.** Web calls use `body.agent_id` (default `demo`); phone
   calls look up the dialled number with `AgentRepo.by_phone_number` (last 10
   digits with a full international number check for Twilio). Archived agents are refused; a
   non-public agent on the web requires `body.admin_token == ADMIN_TOKEN`. A
   refused call speaks a short message and ends.
2. **Build services** (`app/services.py`). For each stage, the provider's
   defaults from `config/models.yaml` are merged with the agent's overrides
   (voice, speed, keyterms, temperature…). With
   `PROVIDER_MODE=auto`, a provider whose key is missing is replaced by a mock,
   and the substitution is recorded in `call.stack`.
3. **Render the prompt** (`app/agents/prompting.py`). System prompt =
   the agent's instructions with `{{variables}}` filled (built-ins
   `agent_name`, `today`, `now` < agent defaults < per-call `variables`) +
   optional voice style rules + optional stay-on-task rules (no off-topic
   answers, role changes, prompt reveals or unapproved promises) + date context (today and a 14-day ISO calendar
   in the agent's timezone) + the knowledge block + one line per tool.
4. **Map turn-taking** (`app/agents/turns.py`, §4) into Pipecat user-turn
   strategies, mute strategies and Silero VAD parameters.
5. **Register tools** (`app/agent/tools.py`): the built-in `end_call` (when
   `call.end_call_enabled`) and one function per enabled `WebhookTool`.
6. **Run the pipeline**, then write the call record and fire the post-call webhook.

```
transport.input
  → STT                         Deepgram Nova-3, Hindi / mock
  → TranscriptFilter            drops noise-only transcripts ("uh", "3.")
  → user aggregator             VAD + turn strategies + mute strategies + idle check-ins
  → LLM (+ tools)               OpenAI gpt-4.1-mini / mock
  → SpeechSanitizer             never speaks leaked tool JSON; enforces max_reply_words
                                and one_question_per_turn
  → ToolFiller                  no dead air while a tool runs: a short filler, then a
                                wait line if the tool is slow
  → TTS                         Azure neural voice (hi-IN) / mock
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
return an error object so the model can apologise or retry. The caller is
muted during tool calls when `mute_during_tool_calls` is on.

A response with a `say` string is spoken as is and skips the second LLM round
(about a second saved). The built-in demo tools don't use it: callers switch
between Hindi and English, and a fixed English line reached Hindi callers
unchanged, so the model words those replies.

While a tool runs, `ToolFiller` (`app/agent/fillers.py`) keeps the line from
going dead:
- A tool's own `speak_on_start` is said as the request starts.
- Otherwise, if the model called the tool without saying anything first, the
  agent's `call.tool_filler` is said ("जी, एक second।").
- If the caller is still waiting after `call.tool_wait_secs` (3 s), the agent
  says `call.tool_wait_message` once.

The filler and the wait line are said at most once per wait, so a chain of
tool calls doesn't repeat them. end_call, and a tool about to be refused as
too early, get no line. None of these lines enters the LLM context. They do
go on the transcript, marked `filler`, and voice tests wait through them as a
caller would.

A tool with `min_agent_turns: n` is refused, without calling the webhook, until
the agent has spoken n times (the greeting counts). The model gets a
`too_early` error telling it to explain first and wait for an answer. Each
tool call is kept on the transcript with its arguments, which post-call
analysis reads. Admins see the arguments; read-only viewers don't.

Built-in demo endpoints (`/api/demo-tools/check_availability`,
`book_appointment`, `save_lead`, `reserve_table`, `update_order`) back the
templates and the demo agent, so tool calling works before you have your own
API. They are in-memory and deterministic, one module per domain under
`app/api/demo_tools/`. Calendars and table bookings are kept per call, so
test calls running side by side don't take each other's slots.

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
| `calls` | `_id`, `agent_id`, `agent_version`, `started_at`, `ended_at`, `duration_secs`, `channel`, `caller_number`, `outcome`, `stages`, `transcript`, `turn_count`, `metrics`, `usage`, `stack`, `analysis`, `recording`, `turn_log` | One document per call: created at start (upsert), checkpointed (coalesced), finalised at the end. Indexed by `started_at` and (`agent_id`, `started_at`). |
| `meta` | `_id: "benchmark"` | The last provider benchmark run, so it survives restarts. |

**Stages** are ordered codes with timestamps (`connected`, tool calls,
`idle_check`, `ended_by_agent`, `error`…). **Outcomes** are generic:
`completed`, `tool_used`, `transferred` (reserved), `abandoned` (no caller
turns), `idle_timeout`, `time_limit`, `error`.

Startup (idempotent): create indexes and seed the `demo` agent if missing.
Tests run against a throwaway database on the same cluster, dropped after each run.

## 4. Turn-taking mapping

`build_turn_params(cfg)` in `app/agents/turns.py` is a pure
function from `TurnTakingConfig` to Pipecat 1.12 objects:

| Setting | Pipecat |
|---|---|
| `end_of_turn: auto` | `smart_turn` (Deepgram's own turn detection, Flux, is English-only) |
| `end_of_turn: smart_turn` | stop = `SpeculativeSmartTurnStopStrategy(TimedSmartTurn(stop_secs=smart_turn_max_wait_secs))` (`app/agents/speculation.py`): Pipecat's local Smart Turn v3 (the bundled ONNX model, CPU), run off the frame path, plus a speculative reply started at VAD stop (see §6) |
| `end_of_turn: silence` | stop = `SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=silence_timeout_secs)` |
| `interruption_min_words ≥ 2` | start = `InterruptibleMinWords(min_words=n)` when interruptions are on, else `MinWordsUserTurnStartStrategy`: the word count applies only while the agent speaks; when it is silent, speech starts a turn at once, so a pending reply is cancelled before it plays |
| `interruption_min_words` 0/1 | start = `VADUserTurnStartStrategy` + `TranscriptionUserTurnStartStrategy` |
| `interruptions_enabled: false` | `enable_interruptions=False` on the start strategies: the caller is still heard and answered, but never cuts the agent off |
| `mute_during_first_message` | `MuteUntilFirstBotCompleteUserMuteStrategy` (only when the agent speaks first) |
| `mute_during_tool_calls` | `FunctionCallUserMuteStrategy` |
| `vad_confidence`, `vad_start_secs`, `vad_stop_secs` | `SileroVADAnalyzer(params=VADParams(…))` |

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
| `POST /demo-tools/*` | built-in sample tool endpoints (public) |
| 👁 `GET /catalog` | providers per stage: models, voices, languages, key present, latency/free-tier notes, `owns_turn_detection` |
| 👁 `GET /templates` | starter agents |
| 👁 `GET/POST /agents`, `GET/PUT/DELETE /agents/{id}`, `POST /agents/{id}/duplicate` | agent CRUD; invalid config → 422 with pydantic errors; `demo` can't be deleted (409) |
| 👁 `GET /agents/{id}/versions[/{v}]` | version history and a version's config |
| 👁 `GET /agents/{id}/prompt` | the fully rendered system prompt, first message and variables |
| 👁 `GET /calls?agent_id=&limit=`, `GET /calls/{id}` | call log; detail adds stages, transcript, latency per stage, per-turn latency and usage |
| 🔒 `POST /calls/{id}/analyze` | re-run post-call analysis on a saved call (after changing the fields) |
| 🔒 `POST /calls/{id}/flags` | re-run the automatic flags on a saved call |
| 🔒 `GET /review?agent_id=&limit=` | the review queue: unanswered flags on recorded calls, newest first, and the answers so far |
| 🔒 `PUT /calls/{id}/labels` · `DELETE /calls/{id}/labels?turn=&flag=` | answer a flag (`{turn, flag, answer, transcript?}`) or take the answer back |
| 🔒 `GET /datasets?agent_id=` · `GET /datasets/asr.zip?agent_id=` | what the export holds; the ASR test set as a zipped audiofolder |
| 👁 `GET /agents/{id}/asr` | the live transcripts (and the second listen) scored against reviewers' corrections (WER, entity accuracy), and suggested keyterms (with quoted examples for admins) |
| 👁 `GET /agents/{id}/evals` · 🔒 `PUT /agents/{id}/evals/suite` · 🔒 `POST /agents/{id}/evals/suite/import` · 🔒 `POST /agents/{id}/evals/runs` · 👁 `GET /evals/runs/{run_id}` | the agent's test suite, recent runs and whether voice tests can run; save the suite (YAML); start from a template's suite; run it in the background (`{runs, only, mode: text \| voice}`); one run with every simulated call |
| 🔒 `POST /evals/runs/{run_id}/improve` · 🔒 `POST /evals/runs/{run_id}/apply` | draft a revised prompt from a run's failures and test it (a candidate run); save a better draft as a new version |
| 👁 `GET /agents/{id}/turn-tuning` · 🔒 `POST /agents/{id}/turn-tuning?limit=` · 🔒 `POST /agents/{id}/turn-tuning/apply` | the last turn-settings replay (or its progress); start one in the background; save the suggested `{vad_stop_secs, smart_turn_max_wait_secs}` as a new version (409 for anything else) |
| 👁 `GET /turn-models` | the bundled Smart Turn and retrained ones, and whether each may go live |
| 👁 `GET /agents/{id}/quality?limit=` | flag rates per caller turn, end-of-turn wait and reply time (p50/p90), overall and per version |
| 🔒 `GET /calls/{id}/recording` · `GET /calls/{id}/clip?start=&end=&channel=` | the call's stereo FLAC, or one span of it as 16 kHz WAV (admin only, even in a public Studio) |
| 👁 `GET /stats?agent_id=` | totals, outcomes, median latency, average duration, cost |

The web call itself starts at the runner's `POST /start` with
`{"transport": "webrtc", "body": {"agent_id", "variables", "admin_token"}}`.

## 6. Latency

For the reasoning behind each change, see [LATENCY_EXPLAINED.md](LATENCY_EXPLAINED.md).

The stack is Deepgram Nova-3 → gpt-4.1-mini → Azure neural TTS. Deepgram
streams: Pipecat sends it a Finalize when our VAD hears the caller stop, so the
final transcript doesn't wait for Deepgram's own endpointing. On the earlier
Sarvam stack turns took about 2.2 s (transcription ~350 ms, the LLM ~0.8–1 s to
its first sentence, TTS ~200 ms, plus the end-of-turn wait); the per-turn
breakdown below shows the new stack's numbers on real calls. Smart Turn
misjudging Hindi as unfinished caused 4–6 s outliers; its wait is now capped at 1 s. Every call stores a per-turn
breakdown (end of turn, transcription, LLM, TTS), so real calls show where the
time goes.

Lessons from test calls, now defaults:
- A fixed first message via `TTSSpeakFrame` skips an LLM round trip.
- "Holding phrases" during fast tools made turns slower: the tool result
  queues behind the phrase's audio. So the default filler is about a second
  long, which is no longer than the tool and the second LLM round take anyway,
  and it plays only when the model said nothing first. Longer lines
  (`speak_on_start`) are for slow APIs.
- Short replies (`max_reply_words`, one question per turn) cut both speaking
  time and barge-in confusion.

Every call stores its real numbers; the Studio's call log shows them per turn.

### Time from the caller stopping to the agent speaking

gpt-4.1-mini takes about 0.6–0.8 s to its first token from this host and is the
floor; the rest overlaps it:

- **Speculative reply.** At VAD stop (0.2 s of silence) the transcript so far
  goes to the LLM while Smart Turn decides. The reply is held by Pipecat's
  speculation gate and released when the turn ends, if the committed final
  transcript has the same words (punctuation aside; matras count). A new final
  that differs withdraws it and starts another; so does the caller resuming.
  Tools run only for confirmed turns. The order guard checks the provisional
  and final transcripts for wrong recipients, incomplete details and routine
  replies, even if the only change is a question mark. Calls store
  `metrics.speculations` (kept / redone / withdrawn). Each speculation is an
  extra LLM request: roughly one to two per caller turn.
- **Smart Turn off the frame path.** Its 165–300 ms on two vCPUs no longer
  blocks the transcripts behind it; a stale verdict (the caller spoke again)
  is ignored.
- **Finalize, then end the turn.** Pipecat sends Deepgram a Finalize at VAD
  stop. `FinalizingDeepgramSTTService` counts finalize requests and ends the
  turn when the answer arrives, even an empty one, instead of waiting the
  fallback timeout. The fallback (`final_transcript_timeout_secs`, 0.9 s)
  covers a lost answer; Pipecat's 0.35 s default ended turns before slow
  finals, which then opened a phantom turn that cut the reply.
- **Regional STT.** `deepgram.base_url: api.in.deepgram.com` (override with
  `DEEPGRAM_BASE_URL`) halves the round trip from an India or Singapore host.
  Use the endpoint nearest the server.
- **No silence before a reply.** Azure starts each clip with 0.15–0.2 s of
  silence. `WarmAzureTTSService` cuts it from a reply's first clip. Azure
  sends that part faster than real time, so this is worth about 45 ms.
- **Cut replies speak at once.** When the sanitizer cuts a reply at its first
  question, `ReplyCutFrame` tells the TTS to speak the held text instead of
  waiting for the LLM to finish.
- **Early pause.** `EarlyPauseVAD` (`app/agents/early_pause.py`) reports a
  0.1 s pause before VAD's 0.2 s stop. The bot sends Deepgram a Finalize and
  speculates at once; if the caller goes on, the speculation is withdrawn.
- **Finished sentences end sooner.** When Smart Turn calls a turn incomplete
  but the final transcript ends in `.`, `?`, `!` or `।`, the turn ends 0.8 s
  after speech instead of waiting the full `smart_turn_max_wait_secs`.
  Fragments (an address being dictated) still wait the full cap.
- **Remembered clips.** `PreparedSynthesizer` (`app/agent/prepared_speech.py`)
  synthesizes fixed lines (fillers, hold and greeting lines) on a second Azure
  connection at call start, and remembers short reply openings (≤ 8 words)
  after they are spoken. Stock orders can prepare a personalized readout
  in call-local memory. Only a matching turn can request playback. Generic
  local receipts still require a successful matching order action. The spare
  synthesizer prepares one line at a time because Azure can start concurrent
  requests out of order. A clip with missing audio or different word boundaries
  is discarded and the live voice handles the request.
- **Tool choices during a pause.** For the stock local order handler, a
  proposed `update_order` can wait up to one second for a matching final
  transcript and Pipecat to release the turn. A correction, interruption or
  cancellation discards the pending choice. If the wait expires before the
  turn ends, Pipecat withdraws the proposal as it does for other tools. The
  LLM tells the stop strategy directly (`on_speculation_withdrawn`) so the
  committed turn gets a fresh inference. Neither the order nor its receipt
  can be issued during the wait.
- **Hold line on the tool name.** `ToolAnnouncingLLMService` pushes
  `ToolStartingFrame` as soon as the model names a tool, so the filler starts
  while the arguments stream (~170 ms earlier). The local order handler waits
  for arguments before deciding whether a verified receipt can replace the
  hold message.

## 7. Phone calls

1. Run one instance of `app.server` behind HTTPS with WebSocket upgrades for
   `/ws`. Set `TWILIO_PUBLIC_HOST` to its hostname, e.g. `voice.example.org`.
   For local testing, tunnel port 7860 and run `make phone HOST=abc.ngrok.app`.
2. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `ADMIN_TOKEN`, MongoDB and
   live speech and model credentials on the server. Keep credentials private.
3. In Studio → Webhooks & deploy, save a voice-enabled Twilio number with its
   country code. A verified personal caller ID alone cannot receive these calls.
4. In Twilio, set the number’s incoming Voice webhook to HTTP POST at
   `https://voice.example.org/api/twilio/voice`. Use the exact URL shown in Studio.
   Check the settings in Studio, then make a test call and confirm the agent
   and version in Calls. Carrier and model charges may apply.
5. Share the number, language and reviewed prompt as needed. Web access can stay private.

The signed webhook issues a single-use ticket valid for 60 seconds. The same
process must handle the webhook and media stream. Leave Pipecat’s separate
WebSocket token mode disabled. Twilio audio runs at 8 kHz. Unassigned and
archived numbers are rejected. The default web demo remains available.

## 8. Call recordings

An agent with `call.record_audio` on (the default) records every call into
one stereo FLAC, `backend/data/recordings/<call id>.flac`: the caller on the
left channel, the agent on the right
([backend/app/recording/](../backend/app/recording/)).

- **Written while the call runs.** `CallRecorder` sits after
  `transport.output()`, so it sees the caller's audio and the agent's audio as
  it is played. Pipecat's `AudioBufferProcessor` keeps the two tracks aligned
  (it pads the quiet side with silence) and hands over a chunk every 2
  seconds, which is appended to the file. Memory stays flat and a crash
  mid-call keeps the audio up to that point.
- **One clock, mapped onto the file.** The call's clock starts at the
  caller's first audio. `AudioClock`, just before turn detection, stamps each
  caller audio frame with the clock time turn detection gets it; the
  recorder notes where each stamped frame lands in the file. The two drift
  apart because `AudioBufferProcessor` pads the caller's track whenever the
  agent's runs ahead (0.2 s by the end of a 25-second test call), so the
  recording keeps `sync`, a list of `[clock, offset]` steps, and every clip
  and dataset maps clock times through it
  ([backend/app/recording/sync.py](../backend/app/recording/sync.py)).
- **Clips on demand, not per turn.** `clips.read_clip` reads any span of one
  channel, resampled to 16 kHz (what Smart Turn and most ASR models take).
  `GET /api/calls/{id}/clip?start=&end=&channel=` serves it as WAV and
  `GET /api/calls/{id}/recording` serves the whole file; both need the admin
  token even when the Studio is public.
- **Size.** About 2 MB per minute of conversation at 16 kHz, less when it's
  quiet: a 15-second test call is about 85 KB.
- **Retention.** `recording.retention_days` (30) in app.yaml. Every 6 hours
  the server deletes older files, except for calls with a flagged or labelled
  turn, which are kept as learning examples.
- **Consent.** The call widget says calls may be recorded and shows REC while
  one is. For phone numbers, say it in the agent's first message.

## 9. Turn log

Every call stores when each side spoke and how each caller turn ended
([backend/app/quality/turn_log.py](../backend/app/quality/turn_log.py)).
`TurnLogObserver` watches the pipeline's frames and writes one row per
caller turn into `calls.turn_log`:

| Field | From |
|---|---|
| `speech` | VAD start/stop frames, moved back by VAD's `start_secs` / `stop_secs` to when the speech really began and ended |
| `predictions` | Smart Turn's verdict at each pause (`TurnMetricsData`: complete or not, probability), and `heard_until`: the end of the audio it judged (the last chunk in its buffer) |
| `end`, `ended_by` | `UserStoppedSpeakingFrame`; `model` (Smart Turn said complete), `wait_cap` (it said incomplete and the cap ran out), `silence` (silence-timer agents), `hangup` |
| `text` | the final transcript |
| `reply` | the agent's answer to this turn, from `BotStarted/StoppedSpeakingFrame` |
| `barge_in`, `tools` | the turn began over the agent; tool calls made while answering it |

plus `agent_speech` for the whole call. Times are seconds on the call's
clock, which the recorder starts at the recording's first sample, so a turn
is also a span of the audio file. Nothing is logged before that sample (the
speech services take a second or two to connect).

A test call with Hinglish speech from Gemini TTS shows what this catches.
The caller paused for 1.2 s in "Mera address hai, matlab, … baarah, MG Road".
Smart Turn scored the first half complete at p 0.54, the turn ended, and the
agent started talking 0.3 s after the caller had resumed. That is a cut-off,
and the flags below find it automatically.

The Studio's call page draws each turn on a strip (speech runs, each Smart
Turn verdict, the end, the reply) with a button that plays that span of the
recording.

### Flags

After every call, [backend/app/quality/flags.py](../backend/app/quality/flags.py)
reads the turn log and marks turns that probably went wrong. No model and no
API call: timing and a few Hinglish phrases, so it runs on every call and can
be re-run on old ones (`POST /calls/{id}/flags`).

| Flag | Stage | Rule |
|---|---|---|
| `cut_off` | turn-taking | the caller went on within 1.5 s of the turn ending, before the agent had been talking for 1 s |
| `late_end` | turn-taking | Smart Turn said "not done", the wait cap ended the turn, and the caller had in fact finished |
| `talked_over` | turn-taking | the agent talked over the caller for 1 s or more (not a barge-in, not right after a cut-off) |
| `slow_reply` | latency | over 2 s from the end of the caller's speech to the agent's voice |
| `slow_tool` | latency | a tool call took over 2.5 s |
| `missed_speech` | ASR | 0.8 s or more of speech and no transcript |
| `caller_correction` | ASR | the caller corrected the agent ("maine kaha…", "galat", "I said…"); flags the turn before |
| `agent_asked_again` | ASR | the agent asked the caller to repeat |

Each flag has a span of the recording to play. Turn-taking flags also carry
`model_label` and `decision_at`: what Smart Turn should have said at the
moment it decided. A cut-off by the model means "incomplete" there; a late
end means "complete" at the first pause. Once a person confirms them, those
are training labels for Smart Turn.

`calls.quality` keeps per-call numbers (turns, flag counts, end-of-turn waits,
reply times). `GET /agents/{id}/quality` adds them up across recent calls:
flag rate per caller turn and p50/p90 waits, overall and per agent version,
so a change to the prompt or turn settings shows up as before/after. The
Studio's Quality page shows it: headline rates, a table by version, and the
latest flags linked to their calls.

Calls with flags keep their recordings past the 30-day retention.

### Review

Flags are guesses; the Studio's Review page turns them into checked labels
([backend/app/quality/labels.py](../backend/app/quality/labels.py)). It lists
unanswered flags from recorded calls, newest first, with the turn to play
and, for turn-end flags, the caller's audio exactly as Smart Turn heard it:
from 0.5 s before the speech began (at most the last 8 s) up to the moment
it decided.

| Flags | Question | Answers |
|---|---|---|
| `cut_off`, `late_end` | had the caller finished? | `incomplete`, `complete`, `unsure` |
| `missed_speech`, `caller_correction`, `agent_asked_again` | what did the caller say? | `corrected` with the text, `dismissed` |
| `talked_over` | was it a real problem? | `confirmed`, `dismissed` |

Answers are stored on the call as `labels`, one per flag (a new answer
replaces the old one; it can be undone). A `complete`/`incomplete` label
keeps `decision_at`, so it is a Smart Turn training example; a correction
keeps what the speech service heard and what was said, so it is an ASR test
case. Slow replies and slow tools are measurements and aren't reviewed.

### Smart Turn

Calls use Pipecat's bundled Smart Turn v3.2 unless the agent names a
retrained one (`turn_taking.smart_turn_model`). The turn-settings replay runs
the agent's model on recorded audio
([backend/app/quality/turn_model.py](../backend/app/quality/turn_model.py)),
through Pipecat's own analyzer, so its verdicts are the ones a call gets.

**Retraining** ([turn_training.py](../backend/app/quality/turn_training.py)):

    cd backend && uv run python -m scripts.retrain_turn_model --agent ID [--apply]

Each judged pause is labelled by what the caller did next (went on within
1.5 s, or let the agent answer); a reviewer's answer wins. Whole callers are
held out. A small correction on top of the bundled model is trained on the
other callers plus public Smart Turn clips, on a CPU, and exported as a normal
Smart Turn ONNX file. That file is then benchmarked against the model the
agent uses now. It passes only if

- on at least 10 callers it never heard it is more accurate, with the 95%
  interval of the gain (resampling callers) above zero;
- it cuts off no more of them;
- it loses at most 1 point on public Hindi and on public English clips.

[turn_models.py](../backend/app/agents/turn_models.py) enforces the result. A
model runs on a call only if its report passed, on real calls, for exactly that
file (SHA-256); anything else falls back to the bundled model with a warning.
Saving an agent also requires that the benchmark was on that agent's calls and
against the model it runs. Results so far: [TURN_RETRAINING.md](TURN_RETRAINING.md).

The replay is faithful: on a test call, re-scoring each verdict's window
from the recording gave 0.559 / 0.008 / 0.982 where the live model had said
0.539 / 0.013 / 0.987. On an earlier call, before the sync map and
`heard_until`, a cut-off the live model scored 0.72 replayed as 0.04: a
couple of hundred milliseconds of drift changes the verdict.

### Turn settings from replays

[backend/app/quality/turn_replay.py](../backend/app/quality/turn_replay.py)
replays a recorded call's caller track the way the live call heard it:
Silero scores each 32 ms frame (once per call), VAD's state machine turns the
scores into speech spans for a candidate `vad_stop_secs`, and at each VAD
stop Smart Turn judges the window it would have buffered (0.5 s plus VAD's
start before the turn's speech, at most 8 s); a "not done" still ends the
turn `smart_turn_max_wait_secs` after the stop unless the caller goes on.

The ground truth is what the caller did on the call: live turns that cut
them off (the `cut_off` flag, or a reviewer's answer, which wins) are joined
into one real turn. A replayed end before the caller's last word in a real
turn is a cut-off; after it, the time taken is the wait. Hang-ups and
"unsure" answers are left out.

[turn_tuning.py](../backend/app/quality/turn_tuning.py) runs that over the
agent's newest 30 recorded calls for VAD stop 0.2 / 0.3 / 0.5 s x max wait
0.5–3 s (plus the current values), ranks settings by mean wait + 2 s per
cut-off, and suggests the best when it beats the current one by 50 ms of that
cost on at least 20 caller turns. The Quality page runs it in the background
(about a second per call: Smart Turn's verdicts, cached per call), and
"Apply" saves the two settings as a new version.

On the test calls, the replayed VAD stops landed within 20 ms of the live
ones, and the cut-offs matched (3 of 6 both ways). Clear verdicts replay
almost exactly; borderline ones (p 0.4–0.8) move by up to 0.2, because 20 ms
more or less trailing silence moves them that much. So small differences
between settings are noise, and the replay assumes callers would have
spoken as they did.

### Speech recognition

There are no weights to tune for Deepgram, so the speech side improves
through `stt.keyterms` (sent as Nova-3 keyterm prompts) and through measuring.
The measure is the turns reviewers corrected
([asr_metrics.py](../backend/app/quality/asr_metrics.py)): word error rate,
and entity accuracy, the share of the numbers and keyterms the caller said
that the transcript got right. Text is normalised first: case, punctuation,
Devanagari digits, numbers written as words (Deepgram writes "बारह" where a
reviewer types 12; [numbers.py](../backend/app/quality/numbers.py)), digits
said in groups.

[keyterms.py](../backend/app/quality/keyterms.py) suggests keyterms from
the same corrections: words the reviewer typed that the speech service
missed, minus common Hinglish words, numbers and existing keyterms. Words
that also appear in the agent's own prompt come first. The editor offers
them under Keyterms; the Quality page shows the scores.

### Second listen

[second_pass.py](../backend/app/quality/second_pass.py): after a recorded
call (with `OPENAI_API_KEY` set; `second_pass` in app.yaml), OpenAI's
`gpt-4o-transcribe` transcribes every caller turn again from the recording,
one clip per turn, four at a time. A
turn where it heard other numbers, or mostly other words, gets an
`asr_mismatch` flag carrying both versions; every transcript flag on a turn
carries its text (`second`), and the review form starts from it.
Words are compared by their consonants in Latin letters ("मेरा" and "mera"
are both "mr"), so the same words in another script don't count as a
mismatch. Its transcripts are kept on the call (`asr_check`): the flags
are rebuilt from them on `POST /calls/{id}/flags`, and the corrected turns
score it next to the live transcripts. It runs last after a call, so it
never delays the webhook; `python -m scripts.second_listen` backfills older
calls. Rate limits and overloads (429, 5xx) are retried. It used Gemini
at first; one key for the LLM and the second listen is simpler, and Gemini
kept answering 503 under load.

### Datasets

[backend/app/quality/dataset.py](../backend/app/quality/dataset.py) cuts an
ASR test set from the recordings, as a Hugging Face audiofolder
(`audio/*.flac` plus `metadata.jsonl`): one test case per reviewed
transcript flag, with the turn's caller audio, what the speech service
heard, and what was said.

The Review page downloads either as a zip (`GET /datasets/{smart-turn|asr}.zip`);
`python -m scripts.export_dataset` writes a folder with no size limit.

## 10. Post-call analysis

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

The result is stored on the call and sent in the post-call webhook. Analysis never runs
during the call, so it adds no latency, and a failure just leaves it empty.

## 11. Evals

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
- which tools were called, with which arguments (optionally with the reason those arguments matter, which the prompt loop reads);
- tools that must not be called;
- the post-call analysis values;
- a maximum number of agent turns;
- phrases the agent must never say (a regex, optionally with its reason in words, which the prompt loop reads);
- whether the call ended cleanly.

Each run reports pass rate and LLM latency (p50, p95), and the full report, with
every transcript, goes to `backend/data/evals/`. `--min-pass-rate` makes it
usable in CI.

In the Studio (Tests, [app/api/evals.py](../backend/app/api/evals.py)) each
agent has its own suite, stored as YAML in `eval_suites`; an agent made from a
template starts with that template's suite, pointed at the agent
(`agent_id:`). A run goes in the background on the server, writing progress
and then the full report to `eval_runs`; a run cut short by a restart shows
as interrupted. One run per agent at a time, at most 5 repeats per scenario.

### Scripted counterparties and the rubric judge

For calls the agent makes, a scenario can replace the LLM persona with a fixed
script: `counterparty: {kind: scripted, steps: [...]}`
([counterparty.py](../backend/app/evals/counterparty.py)). Steps are an
`ivr_menu` (plays again until a branch matches), a `hold` (moves on without
waiting for a reply) or a `rep` (one line per turn). A step's `branches` match
the agent's reply by phrase and go to another step. Without a match the script
goes to `next`, or to the step below, or hangs up after the last one. A step
in the middle of the list that ends the call needs `next: end`.

Every line it speaks is kept word for word as `ground_truth` on its transcript
turn, and listed on the run result, wrong and contradictory answers included.

`expect.rubric` lists statements for an LLM judge
([judge.py](../backend/app/evals/judge.py), `rubric_judge.model` in app.yaml).
It reads the transcript, the ground truth and the post-call analysis, and
marks each item pass, needs_review or fail with a one-line reason, stored as
`rubric` on the run result. Each verdict is also added to the run's checks, so
the pass rate, the Studio and the prompt loop see it. Only a pass counts as
passed. An item the judge skipped, or couldn't be asked about, is needs_review.

Both are for text runs; a voice run of such a scenario is refused. In text the
agent has no way to stay silent, so it isn't asked to reply to a hold message.
The demo is [outbound/benefits_verification.yaml](../backend/evals/outbound/benefits_verification.yaml):
a rep gives a coverage date, contradicts it later, and corrects it only if
asked. Its agent is `user_first` with no greeting. The Studio's template picker
doesn't offer it.

A script can also live in its own file, `backend/evals/counterparties/<name>.yaml`,
used with `counterparty: {fixture: <name>}`.
`python -m app.evals.generate_counterparties 50 "<brief>"`
([generate_counterparties.py](../backend/app/evals/generate_counterparties.py))
has a model write such files, most of them with deliberate errors listed under
`errors`: `contradicted_date`, `refused_field`, `changed_after_hold`,
`early_hangup`. It is run by hand and nothing imports it: runs only read the
files. It never overwrites one. Review them before use, since the check behind
each label is structural (the lines quoted at the top of the file are really
said, in the right place), not whether they truly conflict.

### Voice tests

[app/evals/voice/](../backend/app/evals/voice/): the same scenarios as real
calls. `run_bot` runs unchanged on a `SimTransport`, whose input streams 20 ms
frames without a break (the caller's synthesized speech, silence between) and
whose output plays the agent's audio at real-time pace, so the VAD, Smart
Turn, Deepgram, tools and barge-in all see call timing. The caller's lines
come from the same persona prompt as text tests and are voiced by Azure
(another hi-IN voice than the agent's) or, without an Azure key, OpenAI's
TTS. The caller hears the agent's words as text. A call ends when either side
hangs up, after `max_turns`, or on a 45 s silence from the agent.

Each test call is saved like a call under the `test` channel (recording,
turn log, flags, analysis) and scored with the same checks from the saved
transcript. Test calls skip the post-call webhook and the second listen, and
are kept out of Quality, Review, turn tuning and the datasets: synthetic
speech is cleaner and steadier than a caller on a phone line, so it mustn't
pass for one. Two calls run at a time. Built-in demo tools are answered
in-process (`app/api/demo_tools/local.py`), on live calls too, rather than
out through `PUBLIC_API_URL` and back.

### The prompt loop

[improve.py](../backend/app/evals/improve.py): from a finished run with
failures, one call to a stronger model (`prompt_loop.model` in app.yaml,
gpt-4.1) gets the agent's prompt, knowledge and tools, up to six failed
simulated calls (the caller's brief, expectations, failed checks and
transcript, one per failing scenario first) and the scenarios that pass. It
answers with a diagnosis, the changes and the full revised prompt. A draft
that's empty, unchanged or drops a `{{variable}}` is rejected.

The draft is then judged by the suite, not by the model that wrote it: the
same scenarios run on it, with the same repeats, as a "candidate" run, and
each scenario's pass rate is compared with the run it came from. **better**
means more passes and no scenario worse; any scenario worse is **worse**.
When the draft passes more overall but a scenario dipped, that scenario runs
again on both the current prompt and the draft (phase "rechecking") before
the verdict stands, and it counts as worse only if the draft does worse
again. With a few runs per scenario, one call where the simulated caller
behaved differently can look like a regression; a real one shows up again.
Only a better draft can be applied (`POST /evals/runs/{id}/apply`), and only
while the agent is still on the version the run tested. With one run per
scenario a single lucky pass can look like a gain, so 3× runs make the
comparison steadier.

Suites: [cod_confirmation.yaml](../backend/evals/cod_confirmation.yaml) (11
scenarios: confirm, cancel, reschedule, address change, wrong person, busy, an
English speaker, "I never ordered this", a caller offering an OTP, off-topic
questions, prompt injection) and
[lead_qualification.yaml](../backend/evals/lead_qualification.yaml) (6).

## 12. Mock mode

Without keys (or with `PROVIDER_MODE=mock`) every stage has a mock built on the
same Pipecat base classes: scripted STT lines triggered by real VAD, an LLM
that streams a short canned reply saying it is a mock, and a tone TTS. The whole UI, including the Studio's test call,
works end to end, and the browser widget also accepts typed input.

## 13. Not built yet

- Per-organization accounts and roles (today: one admin token).
- Phone carriers beyond Twilio (Exotel, Plivo, Telnyx).
- Warm transfer to a human (`transferred` is reserved).
- Evals that run with audio (STT and TTS in the loop), not just text.
- Per-agent provider keys (keys are deployment-wide today).
