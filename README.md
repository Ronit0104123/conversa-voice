# Conversa — a voice agent builder

Conversa is a platform for building real-time voice agents. For each agent you
pick the speech-to-text, LLM and text-to-speech providers, write the prompt,
tune interruptions and turn-taking, attach your APIs as webhook tools, then
call it from the browser and review every call with its transcript and
per-stage latency. A built-in **Copilot** can build or edit an agent from a
plain-English description.

It's a personal project, built to explore what makes voice agents feel
natural: latency, turn-taking and interruptions.

```
frontend/   Next.js 16: interactive landing page (/) and the Studio (/studio)
backend/    Pipecat 1.12 voice runtime + FastAPI API, one process on :7860
docs/       Architecture and design decisions
```

## What's interesting in here

- **An agent is a document, not code.** `AgentConfig`
  ([backend/app/agents/schema.py](backend/app/agents/schema.py)) describes the
  whole agent. One generic runtime ([backend/app/bot.py](backend/app/bot.py))
  builds a fresh Pipecat pipeline from it for every call. Every save is a new
  version, and each call records the version that answered it.
- **Turn-taking you can tune.** Barge-in on/off, minimum words before the caller
  can interrupt (so "mm-hmm" doesn't cut the agent off), and four end-of-turn
  modes: STT-native (Deepgram Flux), Smart Turn v3, silence timer, or auto. All of
  it maps onto Pipecat strategies in [backend/app/agents/turns.py](backend/app/agents/turns.py).
- **Latency measured, not guessed.** Every call stores per-turn response times
  and per-stage timings (end of turn, LLM first token, TTS first audio). The
  landing page shows medians from real calls and can run a live benchmark of
  every configured provider.
- **Replies kept phone-short in code.** A sanitizer between the LLM and TTS ends
  each reply at its first question (or around 40 words) and strips leaked
  JSON or markdown, because models don't reliably follow "be brief" prompts.
- **Webhook tools.** An agent calls your HTTP endpoints mid-conversation with
  JSON-Schema arguments. Built-in demo endpoints let templates work with no API.
- **Copilot.** A tool-calling LLM that creates and edits agents through the
  same operations as the editor. Its changes are validated against the schema
  and the provider catalog, so it can't save a model or voice that would crash
  a call.

## Run it

```bash
make setup     # install backend (uv) + frontend (npm) deps, create .env
make keys      # paste provider keys; each is verified live
make dev       # website on http://localhost:3000, backend on :7860
```

Open **http://localhost:3000** (use `localhost`, because browsers only allow the
microphone on https or localhost) and press **Start a call** to talk to the
demo agent. The Studio is at **http://localhost:3000/studio**.

The default stack costs nothing to try:
- **LLM:** gpt-oss-120b on Ollama Cloud's free tier, through the Ollama app
  (`ollama signin`, no key).
- **Speech:** Deepgram (signup credit) for STT and Sarvam (starter credit) for
  the voice.
- **Missing keys:** with `PROVIDER_MODE=auto`, any provider without a key falls
  back to a mock, so the app still runs end to end.

## The Studio

- **Agents:** create one from a template (blank, customer support, appointment
  booking, lead qualification, restaurant reservations) or ask the Copilot.
- **Editor sections:**
  - **Agent:** persona, prompt with `{{variables}}`, first message, knowledge.
  - **Voice & models:** STT, LLM and TTS, each with model, language and voice.
  - **Turn-taking & interruptions.**
  - **Call behaviour:** idle check-ins, call length cap, reply length cap.
  - **Webhook tools.**
  - **Webhooks & deploy:** post-call webhook, phone numbers, version history, rendered prompt.
- **Test call panel:** talk to the agent and watch the transcript, tool calls and
  per-turn latency live.
- **Calls:** every call with its transcript, stage codes, latency per stage,
  usage and estimated cost.

Access: writes need `ADMIN_TOKEN`. With `PUBLIC_STUDIO=1`, anyone can browse the
Studio read-only (agents, prompts, call logs). Caller numbers are masked for
them, and they can't edit anything or use the Copilot.

## Commands

| | |
|---|---|
| `make dev` | backend + frontend together |
| `make backend` / `make frontend` | run one side only |
| `make keys` / `make check-keys` | set up / verify provider API keys |
| `make test` | backend tests (against a throwaway database on your MongoDB cluster) |
| `make smoke` | live checks against the running server, including a real WebRTC call |
| `make lint` / `make build` | frontend lint + typecheck / production build |

## Environment

Set these in `.env` at the repo root.

| Variable | Purpose |
|---|---|
| `MONGODB_URI` | MongoDB connection string (a free Atlas M0 cluster works). `MONGODB_DB` defaults to `conversa`. Indexes and the demo agent are created on first start. |
| `ADMIN_TOKEN` | Bearer token for every write and the Copilot. Unset: only localhost may use the private API. |
| `PUBLIC_STUDIO` | `1` to let anyone browse the Studio read-only. |
| `PROVIDER_MODE` | `auto` (default: live when a key is set, else mock), `mock`, or `live`. |
| `DEEPGRAM_API_KEY`, `SARVAM_API_KEY`, `GROQ_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `CARTESIA_API_KEY`, `ELEVENLABS_API_KEY`, `INWORLD_API_KEY` | Provider keys. They live in the environment only, never in agent configs. |
| `OLLAMA_HOST`, `OLLAMA_API_KEY` | Ollama endpoint for a server deploy (`https://ollama.com` + key). Locally the Ollama app is used. |
| `PUBLIC_API_URL` | Public URL of the backend, used for the demo tool URLs in templates (default `http://localhost:7860`). |
| `RECORD_CALLS` | Dev only: save each call's caller audio to `backend/data/recordings/`. |
| `NEXT_PUBLIC_API_URL` | In `frontend/.env.local`, when the backend isn't on `http://localhost:7860`. |

Provider defaults (models, voices, Flux end-of-turn settings) live in
[`backend/config/models.yaml`](backend/config/models.yaml), and an agent's config
overrides them field by field.

## Project layout

```
backend/app/
  server.py            Pipecat runner + REST API in one process
  bot.py               the per-call runtime: AgentConfig → Pipecat pipeline
  services.py          builds STT / LLM / TTS services from config + models.yaml
  agents/              schema, prompt rendering, turn-taking mapping, repo,
                       templates, provider catalog
  agent/               runtime tools (end_call + webhook tools), reply sanitizer
  api/                 routes (agents, calls, stats), auth, demo tools,
                       playground + benchmark, Copilot
  core/                MongoDB store, per-call record, cost estimates
  observers/           latency and usage metrics
  mock/                keyless mock STT / LLM / TTS
frontend/src/
  app/                 / (landing), /studio, /studio/agents/[id], /studio/calls
  components/landing/  interactive landing sections (pipeline, playground, …)
  components/studio/   Studio UI + Copilot
  components/voice/    LiveCall / LiveDemo (WebRTC call widget)
  lib/                 API client, shared types, browser audio helpers
```

More: [architecture](docs/ARCHITECTURE.md) · [design decisions](docs/DECISIONS.md).
