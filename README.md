# Conversa — self-improving Hinglish voice agents

Conversa runs Hinglish voice agents for e-commerce calls, and makes them
better from their own calls. The agents follow the caller between Hindi,
English and a mix of the two. The flagship is a **COD confirmation agent**:
it calls a customer before a cash-on-delivery order ships, and confirms,
cancels, reschedules or changes the address.

Most voice agents fail on the audio side, not in the prompt. The agent cuts
off a caller who paused to read out an order number, mishears "पाँच सौ" or a
pincode, or answers two seconds late. So every call is measured turn by turn,
those mistakes are flagged without anyone listening, and each fix is proven
on past calls before it ships:

```
 real calls ──► record every turn ──► flag what went wrong ──► review into labels
     ▲                                                              │
     │      fast loop: prompt, turn settings, keyterms              │
     └── ship only if better ◄── slow loop: retrain the turn model ◄┘
```

- **Fast loop (minutes, no training).** A prompt fix drafted from failed test
  calls must pass more of the agent's scenarios and break none. Turn settings
  are replayed on the agent's recorded calls. Keyterms come from the words
  speech recognition kept missing.
- **Slow loop (a rented GPU, under an hour).** Smart Turn, the model that
  decides whether the caller has finished, is fine-tuned on reviewed turns,
  then benchmarked against the current model on held-out recorded turns.

Every change is a new agent version, and quality numbers are kept per version,
so each fix has a before and an after.

It's a personal project. The stack is fixed and picked for Hinglish phone
calls: Deepgram Nova-3 in Hindi (speech-to-text), OpenAI GPT-4.1 mini, and
Azure neural voices in hi-IN. The Studio is a thin editor for the agents
under test, not a general agent builder.

```
frontend/   Next.js 16: landing page (/) and the Studio (/studio)
backend/    Pipecat 1.12 voice runtime + FastAPI API, one process on :7860
docs/       Architecture and design decisions
training/   Smart Turn fine-tuning kit (data mix + Modal runner)
```

## The loop, piece by piece

**Record**
- **Every call recorded on two tracks.** The caller and the agent go into one
  stereo FLAC per call (caller left, agent right), written in chunks while
  the call runs. Turn-log timestamps are positions in that file, so any turn
  can be cut out later for review or training. Old recordings are deleted
  after 30 days unless a turn was flagged.
  See [backend/app/recording/](backend/app/recording/).
- **A timed log of every turn.** For each caller turn: when they spoke (VAD),
  what Smart Turn said at each pause and with what probability, why the turn
  ended (model, wait cap, silence timer), and when the agent answered.
  See [backend/app/quality/turn_log.py](backend/app/quality/turn_log.py).
- **Latency per stage.** End of turn, transcription, LLM first token and TTS
  first audio, per turn. The landing page shows the median response time
  from real calls.

**Catch**
- **Bad turns flagged after every call.** Cut-offs, turns the wait cap ended
  late, the agent talking over the caller, slow replies and tools, speech
  with no transcript, callers correcting the agent. These are rules on the
  turn log, with no model, so they cost nothing per call.
  See [backend/app/quality/flags.py](backend/app/quality/flags.py).
- **A second listen.** After each recorded call, Gemini listens to every
  caller turn again. Where it heard other numbers or other words, the turn
  is flagged, and the review starts from its version.
  See [second_pass.py](backend/app/quality/second_pass.py).

**Label**
- **A review queue that turns flags into labels.** Listen to a flagged turn,
  and to exactly what Smart Turn heard before it decided. Then answer: had
  the caller finished, or what did they really say? The answers are the
  training data for turn detection and the test set for speech recognition.
  Both download as Hugging Face audiofolders cut from the recordings.
  See [backend/app/quality/dataset.py](backend/app/quality/dataset.py).

**Fix, and prove it**
- **Prompt fixes judged by the agent's tests.** Each agent has a suite of
  simulated callers in YAML. An LLM plays the customer from a persona, the
  agent runs with its real prompt and tools, and checks assert the tools
  called, the call's outcome, its length, and phrases it must never say.
  *Improve the prompt* drafts a fix from a run's failures and replays the
  same scenarios on the draft. You can apply it as a new version only if it
  passes more and no scenario got worse.
  See [backend/app/evals/](backend/app/evals/).
- **Voice tests.** The same scenarios can run as calls: the caller's lines
  are synthesized and streamed in real time into the agent's real pipeline,
  so speech recognition and turn-taking are tested too. Real calls test them
  better, and the Studio says so. Test calls never feed the quality numbers
  or the datasets.
- **Turn settings tuned by replay.** The agent's recorded calls are replayed
  through VAD and Smart Turn under other stop and wait settings. You see how
  often callers would have been cut off and how long they would have waited.
  One click saves the best as a new version.
  See [backend/app/quality/turn_tuning.py](backend/app/quality/turn_tuning.py).
- **Speech recognition measured where it matters.** Corrected transcripts
  give a word error rate and an entity accuracy: of the numbers and names
  the caller said, how many the transcript got right. Hindi number words
  are normalised to digits first. The words it kept missing are offered as
  keyterms. See [backend/app/quality/asr_metrics.py](backend/app/quality/asr_metrics.py).
- **Turn detection retrained on your calls.** The training kit mixes reviewed
  turns with the public Smart Turn clips in Hindi and English, and fine-tunes
  on one rented GPU (Modal). A benchmark replays recorded turns through
  Pipecat's own analyzer and reports the cut-off and late rates of each
  model, before any agent switches. See [training/smart_turn/](training/smart_turn/).

**Results.** Before-and-after numbers need real calls: enough reviewed turns
to train on and to hold out. The pieces that produce them are the Quality
page (flag rates per version), the Tests page (pass rates per version) and
`backend/scripts/benchmark_smart_turn.py` (cut-off and late rates per model).

## The agent runtime

- **An agent is a document, not code.** `AgentConfig`
  ([backend/app/agents/schema.py](backend/app/agents/schema.py)) describes the
  whole agent. One generic runtime ([backend/app/bot.py](backend/app/bot.py))
  builds a fresh Pipecat pipeline from it for every call. Each call records
  the version that answered it.
- **Turn-taking you can tune.** Barge-in on or off, a minimum number of words
  before the caller can interrupt (so "mm-hmm" doesn't cut the agent off),
  and end of turn by Smart Turn v3 (with a cap on how long it waits when
  unsure) or a silence timer.
  See [backend/app/agents/turns.py](backend/app/agents/turns.py).
- **Replies kept phone-short in code.** A sanitizer between the LLM and TTS
  ends each reply at its first question (or around 40 words) and strips
  leaked JSON or markdown, because models don't reliably follow "be brief"
  prompts. Platform rules keep the agent on its task and refuse prompt
  injection.
- **Webhook tools.** An agent calls your HTTP endpoints mid-conversation with
  JSON-Schema arguments. Built-in demo endpoints let templates work with no
  API. The caller never sits in silence while one runs: the agent says a
  short filler, and a "still checking" line if the API is slow.
- **Post-call analysis.** Each agent declares the fields it wants from a call
  (choice, text, yes/no, number). After hang-up, one LLM call fills them from
  the transcript, and the values are checked against the declared types.
- **Copilot.** A tool-calling LLM that edits agents through the same
  operations as the editor. Its changes are validated against the schema
  and the voice list.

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
  - **Voice & models:** the fixed stack; pick the voice, speed, keyterms and
    temperature.
  - **Turn-taking & interruptions.**
  - **Call behaviour:** idle check-ins, call length cap, reply length cap,
    what the agent says while a tool runs.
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
                       tool fillers, post-call work (analysis, webhook)
  recording/           call recordings: stereo FLAC writer, clips, retention
  quality/             turn log (per-turn timing from pipeline frames),
                       automatic flags, per-version quality report, review
                       labels, datasets, turn tuning by replay, ASR metrics,
                       second listen
  analysis/            post-call extraction of structured fields
  evals/               simulated-caller harness: scenarios, simulator, checks,
                       prompt loop (improve.py), voice/ (voice tests)
  llm/                 small OpenAI client for non-call LLM work
  api/                 routes (agents, calls, stats), evals, quality, review,
                       recordings, datasets, tuning, auth, demo tools,
                       public landing data, Copilot
  core/                MongoDB store, per-call record, cost estimates
  observers/           latency and usage metrics
  mock/                keyless mock STT / LLM / TTS
backend/evals/         template eval suites (YAML)
backend/scripts/       key setup, smoke test, dataset export, Smart Turn
                       benchmark, second-listen backfill
frontend/src/
  app/                 / (landing), /studio, /studio/agents/[id],
                       /studio/calls, /studio/tests, /studio/quality,
                       /studio/review
  components/landing/  landing page: hero with the live demo, how it improves
  components/studio/   Studio UI, editor sections, Copilot
  components/voice/    LiveCall / LiveDemo (WebRTC call widget)
  lib/                 API client, shared types, browser audio helpers
```

More: [architecture](docs/ARCHITECTURE.md) · [design decisions](docs/DECISIONS.md).
