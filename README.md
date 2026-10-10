# Conversa — build voice agents

Conversa is a platform for building real-time voice agents. For each agent you
pick the speech-to-text, LLM and text-to-speech providers, write the prompt,
tune interruptions and turn-taking, attach your APIs as webhook tools, test-call
it in the browser, and review every call with its transcript, per-stage latency
and cost.

An agent is a single versioned JSON document (`AgentConfig`,
[`backend/app/agents/schema.py`](backend/app/agents/schema.py)). The Studio edits
it, the API stores it, and one generic Pipecat runtime builds a fresh pipeline
from it for every call. No agent lives in code.

```
frontend/   Next.js 16 site: landing page + live demo (/), Studio (/studio)
backend/    Pipecat 1.12 voice runtime + FastAPI REST API, one process on :7860
docs/       Architecture, decisions, product brief, platform spec
```

## Quickstart

```bash
make setup     # install backend (uv) + frontend (npm) deps, create .env
make keys      # optional: paste provider keys; each is verified live
make dev       # website on http://localhost:3000, backend on :7860
```

Open **http://localhost:3000** (use `localhost`, not the network IP: browsers
only allow the microphone on https or localhost) and press **Start a call** to
talk to the demo agent. Then open **http://localhost:3000/studio** to build your own.

The default stack is free: the LLM (gpt-oss-120b) runs on Ollama Cloud through
the Ollama app (`ollama signin`, no key), and a Deepgram key (free credit) or
Sarvam key covers speech. With `PROVIDER_MODE=auto`, any provider without a key
falls back to a mock, so the whole app runs end to end with no keys at all.

## The Studio

`/studio` is protected by the admin token (see `ADMIN_TOKEN` below; with it
unset, only requests from localhost are allowed).

- **Agents**: create from a template (blank, customer support, appointment
  booking, lead qualification, restaurant reservations), duplicate, archive, delete.
- **Agent editor** (`/studio/agents/<id>`):
  - **Agent**: persona name, system prompt with `{{variables}}`, first message
    (agent-first or caller-first), knowledge, timezone.
  - **Voice & models**: STT / LLM / TTS provider, model, language, keyterms,
    temperature, voice, speed. Providers without a key are flagged.
  - **Turn-taking & interruptions**: barge-in, minimum words to interrupt,
    mute during the first message or tool calls, end-of-turn mode
    (auto / STT / Smart Turn / silence), Flux end-of-turn threshold, VAD.
  - **Call behaviour**: idle check-ins, max duration, end-call tool, reply length cap.
  - **Tools**: webhook functions with a JSON-Schema parameter editor, plus a
    one-click set of built-in demo tools.
  - **Webhooks & deploy**: post-call webhook, phone numbers, public flag,
    rendered prompt preview, version history.
  - **Test call** panel: talk to the agent and watch transcript, tool calls and
    per-turn latency live.
- **Calls** (`/studio/calls`): every call across agents with transcript, stage
  codes, latency per stage, usage and estimated cost.

Every save bumps the agent's version; each call records the version that served it.

## Commands

| | |
|---|---|
| `make dev` | backend + frontend together |
| `make backend` / `make frontend` | run one side only |
| `make keys` / `make check-keys` | set up / verify provider API keys |
| `make test` | backend unit tests (throwaway Postgres via pgserver) |
| `make smoke` | live checks against the running server, including a real WebRTC call |
| `make lint` / `make build` | frontend lint + typecheck / production build |
| `make phone HOST=x.ngrok.app` | serve inbound Twilio calls (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#phone-calls)) |

## Environment

Set in `.env` at the repo root (`make keys` writes provider keys for you).

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string (e.g. a free [Neon](https://neon.tech) database). Tables are created and the demo agent seeded on first start. Unset: a local SQLite file, for development only. |
| `ADMIN_TOKEN` | Bearer token for the Studio and the private API. Anyone with it can read transcripts and edit agents. Unset: only localhost may call the private API. |
| `PROVIDER_MODE` | `auto` (default: live provider when its key is set, else mock), `mock`, or `live` (fail on missing keys). |
| `DEEPGRAM_API_KEY`, `SARVAM_API_KEY`, `GROQ_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `CARTESIA_API_KEY`, `ELEVENLABS_API_KEY`, `INWORLD_API_KEY` | Provider keys. Keys live in the environment only, never in agent configs. |
| `OLLAMA_HOST`, `OLLAMA_API_KEY` | Ollama endpoint for a server deploy (`https://ollama.com` + key). Locally the Ollama app is used. |
| `PUBLIC_API_URL` | Public URL of the backend, used for the built-in demo tool URLs in templates (default `http://localhost:7860`). |
| `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_HOST`, `SMTP_PORT`, `LEADS_NOTIFY_EMAIL` | "Book a demo" emails. `SMTP_PASSWORD` is a Gmail app password; notifications go to `LEADS_NOTIFY_EMAIL` (default `SMTP_USER`). |
| `RECORD_CALLS` | Dev only: save each call's audio to `backend/data/recordings/`. Off by default. |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | Lets the agent hang up Twilio calls cleanly. |
| `LOG_LEVEL` | Backend log level (default from `backend/config/app.yaml`). |
| `NEXT_PUBLIC_API_URL` | In `frontend/.env.local`, when the backend isn't on `http://localhost:7860`. |

Provider defaults (models, voices, Flux end-of-turn settings) live in
[`backend/config/models.yaml`](backend/config/models.yaml); an agent's config
overrides them per field. Usage caps and feature flags are in `backend/config/app.yaml`.

## Project layout

```
backend/
  app/
    server.py            runner + REST API in one process
    bot.py               the generic per-call runtime: AgentConfig → Pipecat pipeline
    services.py          builds STT / LLM / TTS services from config + models.yaml
    agents/
      schema.py          AgentConfig, the source of truth for an agent
      prompting.py       renders the system prompt and first message per call
      turns.py           turn-taking config → Pipecat turn/mute strategies + VAD
      repo.py            AgentRepo: agents + versions
      templates.py       starter agents and the seeded demo agent
      catalog.py         providers, models and voices for the Studio
    agent/               runtime tools (end_call + webhook tools), reply sanitizer
    api/
      routes.py          /api/* (agents, calls, stats, catalog, leads)
      demo_tools.py      /api/demo-tools/* sample endpoints used by templates
    core/                store (SQLAlchemy), call records, cost estimates, mailer
    observers/           latency and usage metrics
    mock/                keyless mock STT / LLM / TTS
  config/                models.yaml, app.yaml, pricing.yaml
  scripts/               setup_keys.py, smoke_test.py
  tests/
frontend/src/
  app/                   / (landing), /studio, /studio/agents/[id], /studio/calls
  components/landing/    marketing sections
  components/studio/     Studio UI
  components/voice/      LiveCall / LiveDemo (WebRTC call widget)
  lib/                   API client and shared types
```

More: [architecture](docs/ARCHITECTURE.md) · [decisions](docs/DECISIONS.md) ·
[product brief](docs/PRODUCT_BRIEF.md) · [platform spec](docs/PLATFORM_SPEC.md).
