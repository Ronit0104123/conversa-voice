# Conversa — a voice agent builder

Conversa is a platform for building and testing real-time Hinglish voice
agents. They follow the caller between Hindi, English and a mix of the two.
Every agent runs on one fixed stack: Deepgram Nova-3 in Hindi (speech-to-text),
OpenAI GPT-4.1 mini and Azure neural voices in hi-IN (voice). For each agent
you write the prompt, pick a voice, tune interruptions and turn-taking, attach your APIs as webhook tools, then
call it from the browser or a phone number, and review every call with its
transcript and per-stage latency. A built-in **Copilot** can build or edit an
agent from a plain-English description.

**Post-call analysis** turns each call into structured fields like
`disposition` or `next_step`.

The flagship demo is a **Hinglish COD confirmation agent**: it calls an
e-commerce customer before a cash-on-delivery order ships, and confirms,
cancels, reschedules or changes the address. A **lead qualification** agent
shows the same platform on a sales use case. Both are measured with a
simulated-caller eval suite.

It's a personal project, built to explore what makes voice agents feel
natural: latency, turn-taking and interruptions.

```
frontend/   Next.js 16: landing page (/) and the Studio (/studio)
backend/    Pipecat 1.12 voice runtime + FastAPI API, one process on :7860
docs/       Architecture and design decisions
training/   Smart Turn fine-tuning kit (data mix + Modal runner)
```

## What's interesting in here

- **An agent is a document, not code.** `AgentConfig`
  ([backend/app/agents/schema.py](backend/app/agents/schema.py)) describes the
  whole agent. One generic runtime ([backend/app/bot.py](backend/app/bot.py))
  builds a fresh Pipecat pipeline from it for every call. Every save is a new
  version, and each call records the version that answered it.
- **Turn-taking you can tune.** Barge-in on/off, minimum words before the caller
  can interrupt (so "mm-hmm" doesn't cut the agent off), and end of turn by
  Smart Turn v3 (with a cap on how long it waits when unsure) or a silence timer. All of
  it maps onto Pipecat strategies in [backend/app/agents/turns.py](backend/app/agents/turns.py).
- **Latency measured, not guessed.** Every call stores per-turn response times
  and per-stage timings (end of turn, LLM first token, TTS first audio). The
  landing page shows the median response time from real calls.
- **Replies kept phone-short in code.** A sanitizer between the LLM and TTS ends
  each reply at its first question (or around 40 words) and strips leaked
  JSON or markdown, because models don't reliably follow "be brief" prompts.
- **Webhook tools.** An agent calls your HTTP endpoints mid-conversation with
  JSON-Schema arguments. Built-in demo endpoints let templates work with no API.
  The caller never sits in silence while one runs: the agent says a short
  filler, and a "still checking" line if the API is slow.
- **Every call recorded as two tracks.** The caller and the agent go into one
  stereo FLAC per call (caller left, agent right), written in chunks while
  the call runs. The turn log's timestamps are positions in that file, so any
  turn can be cut out later for review or training without saving a clip per
  turn. Old recordings are deleted after 30 days unless a turn was flagged.
  See [backend/app/recording/](backend/app/recording/).
- **A timed log of every turn.** For each caller turn: when they spoke (VAD),
  what Smart Turn said at each pause and with what probability, why the turn
  ended (model, wait cap, silence timer), and when the agent answered. The
  times are positions in the recording, so the Studio can play any turn.
  See [backend/app/quality/turn_log.py](backend/app/quality/turn_log.py).
- **Bad turns flagged after every call.** Cut-offs, turns the wait cap ended
  late, the agent talking over the caller, slow replies and tools, speech
  with no transcript, callers correcting the agent. Rules on the turn log, no
  model, so it costs nothing per call. The agent's quality numbers (flag rate
  per turn, end-of-turn wait) are kept per version for before/after.
  See [backend/app/quality/flags.py](backend/app/quality/flags.py).
- **A review queue that turns flags into labels.** Listen to a flagged turn
  (and to exactly what Smart Turn heard before it decided), then answer:
  had the caller finished, or what did they really say. Answers are the
  training data for turn detection and the test set for speech recognition.
  Both download as Hugging Face audiofolders, cut from the recordings
  (see [backend/app/quality/dataset.py](backend/app/quality/dataset.py)).
- **Fine-tune turn detection on your own calls.** The training kit mixes the
  reviewed turns with the public Smart Turn clips in your languages and
  retrains it on one rented GPU (Modal). A benchmark replays the recorded
  turns through Pipecat's own analyzer, so you see the cut-off and late
  rates for each model before an agent switches. See
  [training/smart_turn/](training/smart_turn/).
- **Turn settings tuned on your own calls.** The Quality page replays the
  agent's recorded calls through VAD and Smart Turn under other stop and
  wait settings, and shows how often callers would have been cut off and
  how long they would have waited. One click saves the best as a new
  version. See [backend/app/quality/turn_tuning.py](backend/app/quality/turn_tuning.py).
- **Speech recognition measured where it matters.** Corrected transcripts
  give a word error rate and an entity accuracy: of the numbers and names
  the caller said, how many the transcript got right. The words it kept
  missing are offered as keyterms in the editor. After each recorded call,
  Gemini listens to every caller turn again; where it heard other numbers
  or other words, the turn is flagged and the review starts from its
  version. See [backend/app/quality/asr_metrics.py](backend/app/quality/asr_metrics.py)
  and [second_pass.py](backend/app/quality/second_pass.py).
- **Post-call analysis.** Each agent declares the fields it wants from a call
  (choice, text, yes/no, number). After hang-up, one LLM call fills them from
  the transcript, and the values are coerced against the declared types.
- **Evals with a simulated caller.** An LLM plays the customer from a persona
  in YAML, the agent runs with its real prompt and real webhook tools, and
  checks assert which tools were called, the analysis result, turn count and
  phrases it must never say. Run them from the Studio's Tests page, or with
  `make evals` for the COD and lead suites.
- **Copilot.** A tool-calling LLM that creates and edits agents through the
  same operations as the editor. Its changes are validated against the schema
  and the voice list, so it can't save a voice that would crash a call. Opened on an agent, it works only on that agent and remembers its
  conversation about it until you clear the chat.

## Run it

```bash
make setup     # install backend (uv) + frontend (npm) deps, create .env
make keys      # paste provider keys; each is verified live
make dev       # website on http://localhost:3000, backend on :7860
```

Open **http://localhost:3000** (use `localhost`, because browsers only allow the
microphone on https or localhost) and press **Start a call** to talk to the
demo agent. The Studio is at **http://localhost:3000/studio**.

Keys:
- **Deepgram** (free credit on signup) for speech-to-text.
- **OpenAI** for the language model.
- **Azure AI Speech** (free F0 tier) for the voice: `AZURE_SPEECH_KEY` and
  `AZURE_SPEECH_REGION`, the region of your Speech resource.
- **Missing keys:** with `PROVIDER_MODE=auto`, any provider without a key falls
  back to a mock, so the app still runs end to end.

## The Studio

- **Agents:** create one from a template (blank, COD confirmation, lead
  qualification, customer support, appointment booking, restaurant
  reservations) or ask the Copilot.
- **Editor sections:**
  - **Agent:** persona, prompt with `{{variables}}`, first message, knowledge.
  - **Voice & models:** STT, LLM and TTS, each with model, language and voice.
  - **Turn-taking & interruptions.**
  - **Call behaviour:** idle check-ins, call length cap, reply length cap.
  - **Webhook tools.**
  - **Post-call analysis:** the fields to extract and the headline result.
  - **Webhooks & deploy:** post-call webhook, phone numbers, version history, rendered prompt.
- **Test call panel:** talk to the agent and watch the transcript, tool calls and
  per-turn latency live.
- **Calls:** every call with its transcript, analysis, stage codes, latency per
  stage, usage and estimated cost.
- **Tests:** each agent's suite of simulated callers (agents made from a
  template start with its suite), runs in the background, and every simulated
  call with the checks it failed. Run them in text (fast, behaviour) or in
  **voice**: the caller's lines are spoken into the agent's real pipeline, so
  speech-to-text and turn-taking are tested too (real calls still test them
  better). **Improve the prompt** drafts a fix from a
  run's failures, runs the same scenarios on the draft, and lets you apply it
  as a new version only if it passes more and no scenario got worse.
- **Quality:** flag rates per caller turn for each version, and turn
  settings replayed on the agent's recorded calls.
- **Review:** flagged turns to listen to and answer, and the dataset downloads.

Access: writes need `ADMIN_TOKEN`. With `PUBLIC_STUDIO=1`, anyone can browse the
Studio read-only (agents, prompts, call logs). Caller numbers are masked for
them, and they can't edit anything or use the Copilot.

## Commands

| | |
|---|---|
| `make dev` | backend + frontend together |
| `make backend` / `make frontend` | run one side only |
| `make keys` / `make check-keys` | set up / verify provider API keys |
| `make test` | backend tests. Database tests use a throwaway database on `MONGODB_URI` and are skipped if it can't be reached |
| `make smoke` | live checks against the running server, including a real WebRTC call |
| `make evals` | simulated-caller evals for the COD and lead qualification agents (`ARGS="--runs 3"` to pass options) |
| `make lint` / `make build` | frontend lint + typecheck / production build |

## Environment

Set these in `.env` at the repo root.

| Variable | Purpose |
|---|---|
| `MONGODB_URI` | MongoDB connection string (a free Atlas M0 cluster works). `MONGODB_DB` defaults to `conversa`. Indexes and the demo agent are created on first start. |
| `ADMIN_TOKEN` | Bearer token for every write and the Copilot. Unset: only localhost may use the private API. |
| `PUBLIC_STUDIO` | `1` to let anyone browse the Studio read-only. |
| `PROVIDER_MODE` | `auto` (default: live when a key is set, else mock), `mock`, or `live`. |
| `DEEPGRAM_API_KEY`, `OPENAI_API_KEY`, `AZURE_SPEECH_KEY` | Provider keys. They live in the environment only, never in agent configs. |
| `AZURE_SPEECH_REGION` | Region of the Azure Speech resource (default `centralindia`). |
| `GOOGLE_API_KEY` | Optional: Gemini listens to each recorded call again to catch mishearings. |
| `PUBLIC_API_URL` | Public URL of the backend (default `http://localhost:7860`). Used for the demo tool URLs in templates. |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | Inbound phone calls: lets `end_call` hang up a Twilio call. |
| `NEXT_PUBLIC_API_URL` | In `frontend/.env.local`, when the backend isn't on `http://localhost:7860`. |

The stack (models, language and the default voice) lives in
[`backend/config/models.yaml`](backend/config/models.yaml). An agent sets its
voice, speed, keyterms, temperature and turn-taking.

## Project layout

```
backend/app/
  server.py            Pipecat runner + REST API in one process
  bot.py               the per-call runtime: AgentConfig → Pipecat pipeline
  services.py          builds STT / LLM / TTS services from config + models.yaml
  agents/              schema, prompt rendering, turn-taking mapping, repo,
                       stack + voice list, templates/ (one file per template)
  agent/               runtime tools (end_call + webhook tools), reply sanitizer,
                       post-call work (analysis, webhook)
  recording/           call recordings: stereo FLAC writer, clips, retention
  quality/             turn log (per-turn timing from pipeline frames),
                       automatic flags, per-agent quality report,
                       review labels
  analysis/            post-call extraction of structured fields
  evals/               simulated-caller harness: scenarios, simulator, checks
  llm/                 small OpenAI client for non-call LLM work
  api/                 routes (agents, calls, stats),
                       auth, demo tools, public landing data, Copilot
backend/evals/         eval suites (YAML)
  core/                MongoDB store, per-call record, cost estimates
  observers/           latency and usage metrics
  mock/                keyless mock STT / LLM / TTS
frontend/src/
  app/                 / (landing), /studio, /studio/agents/[id],
                       /studio/calls
  components/landing/  landing page: hero with the live demo, how it works
  components/studio/   Studio UI, editor sections, Copilot
  components/voice/    LiveCall / LiveDemo (WebRTC call widget)
  lib/                 API client, shared types, browser audio helpers
```

More: [architecture](docs/ARCHITECTURE.md) · [design decisions](docs/DECISIONS.md).
