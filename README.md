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

The LLM works for free through the Ollama app (`ollama signin`). Add a free Sarvam
key (or Deepgram) for voice; without one, speech is simulated and you can **type**
to the real assistant in the call widget. Nothing is downloaded or run locally.

**Try it:** press **Start a call** and say *"I'd like to book my annual physical,
I'm Jordan Lee, born March 3rd, 1988."* Other demo patients: Marcus Johnson
(7/14/1962, has a follow-up to move and takes metformin) and Priya Shah
(11/21/1975, has a physical to cancel). Watch the call appear live in `/dashboard`.

## The stack: free for now, all cloud

| Layer | Default (free) | Fallback / upgrade |
|---|---|---|
| Speech-to-text | **Deepgram Flux** (most accurate in testing, owns end-of-turn) | Sarvam Saaras for Hindi-heavy clinics |
| LLM | **gpt-oss-120b** on Ollama Cloud (no key) | **Groq paid tier**: ~3x faster, ≈₹1/call (`LLM_PROVIDER=groq`) |
| Text-to-speech | **Sarvam Bulbul v3**, voice "priya" | Deepgram Flux TTS, Cartesia |
| Database | **PostgreSQL** (Neon) | any Postgres via `DATABASE_URL` |

Switch any layer with `STT_PROVIDER` / `LLM_PROVIDER` / `TTS_PROVIDER` in `.env`.

**Measured on real spoken calls from India (2026-10-06)**, caller's last word → Ava's voice:

| Setup | Median |
|---|---|
| Deepgram Flux + Ollama (before) | 3.7 s |
| Sarvam + Ollama + instant tool confirmations | 2.6 s (but clipped words) |
| **Deepgram Flux STT + Sarvam voice + Ollama (now)** | **2.6 s, every word right** |
| + paid Groq LLM (expected) | ~1.3–1.5 s |

Remaining time is the free LLM (~1–1.5 s per turn). Groq's *free* tier can't run calls
(8k tokens/min ≈ 2 requests); Cerebras no longer has a free tier.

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
  token usage and cost estimates, and full transcripts in PostgreSQL → `/dashboard`.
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
- `.env` → `DATABASE_URL`: PostgreSQL (e.g. a free [Neon](https://neon.tech) database). Tables are
  created and demo data seeded on first start. Unset = local SQLite file (dev fallback only).
- `frontend/.env.local`: `NEXT_PUBLIC_API_URL` if the backend isn't on `localhost:7860`

Before handling real patient data, work through [docs/HIPAA.md](docs/HIPAA.md).
