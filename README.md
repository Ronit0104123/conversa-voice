# Conversa — the AI front desk for healthcare

Ava answers patient calls in real time: she verifies identity, books, reschedules
and cancels appointments, sends refill requests, answers clinic FAQs, recognises
emergencies, and hands off to staff with a summary. The repo contains the voice
agent, a marketing site with a live in-browser demo, and an operator dashboard.

```
frontend/   Next.js 16 site (landing page, live demo, /dashboard)
backend/    Pipecat 1.12 voice agent + FastAPI REST API (one process)
docs/       Architecture & research, HIPAA checklist, decisions
```

## Quickstart

```bash
make setup     # installs backend (uv) + frontend (npm) deps, creates .env
make keys      # paste your free Deepgram key (verified live) — optional extras too
make dev       # open http://localhost:3000  (use localhost, not the network IP)
```

The LLM already works for free through the Ollama app (`ollama signin`). Until a
Deepgram key is added, speech is simulated and you can **type** to the real
assistant in the call widget. Nothing is downloaded or run locally.

**Try it:** press **Start a call** and say *"I'd like to book my annual physical,
I'm Jordan Lee, born March 3rd, 1988."* Other demo patients: Marcus Johnson
(7/14/1962, has a follow-up to move and takes metformin) and Priya Shah
(11/21/1975, has a physical to cancel). Watch the call appear live in `/dashboard`.

## The stack: free for now, all cloud

| Layer | Default (free) | Paid upgrade | India preset |
|---|---|---|---|
| Speech-to-text + turn-taking | Deepgram **Flux** ($200 credit, no card) | — | Sarvam Saaras v4 (Hindi/English/Hinglish) |
| LLM | **gpt-oss-120b** on Ollama Cloud (no key) · or Groq free tier | Claude Haiku 4.5 | — |
| Text-to-speech | Deepgram **Flux TTS** (same key) | Cartesia Sonic | Sarvam Bulbul v3 |

Switch any layer with `STT_PROVIDER` / `LLM_PROVIDER` / `TTS_PROVIDER` in `.env`.

**Measured latency** (free stack, real calls, 2026-10-05):

| Stage | Median |
|---|---|
| Greeting after connect | 0.35–1.1 s |
| Caller finishes → Ava speaks (simple question) | 0.86–1.27 s |
| …turns that use a tool (look up / book) | 1.6–2.2 s |
| LLM first token / TTS first audio | 0.6 s / 0.09 s |

With real Flux STT, add about 0.26 s for end-of-turn, partly hidden by eager end-of-turn.
Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What's in the box

- **Agent tools with real guardrails** (`backend/app/agent/tools.py`): no chart
  access before name + DOB verification, can only book slots it actually
  offered *and only after the caller answers*, can't double-book, can only
  cancel the caller's own visits.
- **Natural conversation**: barge-in, greeting on connect, idle check-ins, a
  hard session cap, and emergency / no-medical-advice rules in the prompt.
- **PHI minimisation**: the browser gets function *names* only, plus sanitised
  action cards; list APIs show initials.
- **Observability**: per-turn latency (STT/LLM/TTS TTFB, voice-to-voice),
  token usage and cost estimates, and full transcripts in SQLite → `/dashboard`.
- **Demo-request capture**: the landing-page form posts to `POST /api/leads`.

## Commands

| | |
|---|---|
| `make dev` | backend + frontend together |
| `make keys` / `make check-keys` | set up / verify API keys |
| `make test` | backend unit tests (tools, consent guard, scheduler, API, providers) |
| `make smoke` | live checks against the running server: every endpoint + a real WebRTC call |
| `make lint` / `make build` | frontend lint + typecheck / production build |
| `make phone HOST=x.ngrok.app` | serve a real Twilio number (see docs) |

## Configuration

- `backend/config/clinic.yaml`: the practice (hours, providers, insurance, visit types)
- `backend/config/models.yaml`: providers, models, voices
- `backend/config/app.yaml`: caps, feature flags, provider mode
- `frontend/.env.local`: `NEXT_PUBLIC_API_URL` if the backend isn't on `localhost:7860`

Before handling real patient data, work through [docs/HIPAA.md](docs/HIPAA.md).
