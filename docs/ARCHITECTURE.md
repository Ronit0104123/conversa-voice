# Architecture & research

_Last reviewed 2026-10-05._

## 1. Market context: what we're building against

Healthcare is the fastest-growing segment of the voice-agent market (~38% CAGR;
roughly $0.65B in 2025 → $11.6B by 2034 per industry estimates). Scheduling is
the dominant use case because it's the highest-volume call type.

| Company | Focus | Notes |
|---|---|---|
| Assort Health | Specialty-practice call centers | EHR-embedded scheduling, triage, refills; raised ~$102M in 4 months; reports abandonment 41% → 8% |
| Hello Patient | Outpatient groups | Voice + SMS + chat, inbound & outbound; 5M+ conversations |
| Hippocratic AI | Clinical-adjacent outreach | Own model stack (Polaris); discharge follow-up, chronic care |
| Hyro | Health systems | Patient engagement / navigation |
| Vapi, Retell | Developer infrastructure | What builders use instead of their own pipeline |

**Where Conversa competes:** a front desk that resolves calls end to end
(not message-taking), with guardrails enforced in code, sub-second turns, and
transparent per-call analytics. The pitch leads with a live demo, because most
competitors only show recordings.

**Pain-point data used on the site** (all linked from the page):
- Practices miss 23–42% of inbound calls (Patient Prism 2026, citing MGMA benchmarks).
- 74% of patients would switch providers after a poor phone experience (Keona Health).
- MGMA Dec 2025 poll: no-shows (27%) and phone access (22%) are top 2026 access priorities.
- ~$150B/yr estimated cost of missed appointments to US healthcare (widely cited estimate).

## 2. Model choices

> **Current default: the free cloud stack.** Deepgram Flux STT + gpt-oss-120b
> (Ollama Cloud via the Ollama app, or Groq) + Deepgram Flux TTS. The paid
> options below (Claude Haiku 4.5, Cartesia) are one env var away. Nothing runs
> locally: the laptop has 8 GB RAM and limited disk.
>
> **Latency lessons from real test calls (2026-10-05):**
> - A fixed greeting via `TTSSpeakFrame` skips an LLM round trip (~1.2 s saved).
> - "Holding phrases" during tool calls made things *slower*. Pipecat delivers the
>   tool result downstream behind the phrase's audio, so the follow-up LLM call
>   waited ~1.8 s. Our tools take ~10 ms, so no filler is best.
> - Warming the LLM (1-token request) while the greeting plays removes the
>   first-turn cold start on the free tier.
> - Shorter turns (≤25 words, max 2 offered slots) cut both speaking time and
>   barge-in confusion.
> - Consent guard: gpt-oss sometimes booked before the caller chose and even
>   voiced the caller. `book_appointment` now refuses until the caller has spoken
>   after the offer.

### Speech-to-text: Deepgram Flux (default)
- Built for voice agents: transcription and **end-of-turn detection** in one
  model. Coval measured a median EOT under 300 ms (Apr 2026).
- Removes the separate turn-detection model: the bot uses
  `ExternalUserTurnStrategies` so Flux decides when the caller has finished.
- `keyterm` boosting for drug names, provider names and the clinic name (added
  automatically from `clinic.yaml`).
- `eot_threshold: 0.75` is slightly more patient than the default, because
  patients pause while recalling dates of birth.
- Fallback: **Nova-3 Medical** with Pipecat's local **Smart Turn v3** model.
- BAA: available on Deepgram Enterprise.

### LLM: Claude Haiku 4.5 (default)
- $1 / $5 per MTok. Thinking is off by default, which matters for latency in voice.
- Strong, reliable tool use; streaming; prompt caching enabled (the system
  prompt is stable within a day, so cache hits across calls).
- Alternate: **Claude Sonnet 5.5** (`LLM_PROVIDER=anthropic_sonnet`, $2 / $10)
  with `thinking: between_tools` for complex intake flows. Note that Pipecat's
  default of `disabled` is rejected by Sonnet 5.5, so the config sets it explicitly.
- Note: an earlier `pricing.yaml` listed Haiku 4.5 at $0.80/$4. That was Haiku
  3.5 pricing; corrected.

### Text-to-speech: Cartesia Sonic 3.6 (default)
- Lowest time-to-first-audio in 2026 benchmarks (~40–90 ms).
- Voice "Katie" (`f786b574-…`): Cartesia's recommended stable, realistic voice
  for agents. Emotive "studio" voices test worse on phone calls.
- Alternates: ElevenLabs Flash v2.5 (~75 ms, very consistent), Inworld TTS-2
  (top of the Artificial Analysis realtime TTS arena).

### Latency budget (one turn)
| Stage | Target |
|---|---|
| End-of-turn (Flux) | ~260 ms |
| LLM first token (Haiku, cached prompt) | ~350–400 ms |
| TTS first audio | ~90 ms |
| Network / transport | ~70 ms |
| **Voice-to-voice** | **~0.8 s** |

Every call records the real numbers (`metrics` table, `/dashboard`).

## 3. System design

```
Browser (WebRTC) ─┐                       ┌─ /api/* (dashboard, leads, config)
Twilio (WS)  ─────┼─ Pipecat runner :7860 ┤
                  │                       └─ bot(): one pipeline per call
                  ▼
transport.in → STT → user aggregator (VAD, turn strategy, mute, idle)
             → LLM (+tools) → TTS → transport.out → assistant aggregator
                     │
                     └─ tools → app/clinic/scheduler.py → SQLite (→ EHR/FHIR adapter)
```

- **One process** (`app/server.py`) mounts the REST API on the Pipecat runner's
  FastAPI app, so signalling, phone media streams and the API share a port.
- **Tools are the safety boundary.** Verification, slot provenance and
  ownership checks live in `app/agent/tools.py`, not in the prompt.
- **Scheduler is the integration seam.** `app/clinic/scheduler.py` is the only
  module that touches availability and appointments. Reimplementing it against
  FHIR R4 `Slot` / `Appointment` (or a PM system's API) moves Ava onto a real EHR.
- **RTVI** carries transcripts, bot output, speaking state and our own
  `server-message`s (`action`, `metric`, `session`) to the browser. Function
  call reporting is set to `NAME`, so arguments and results never leave the server.
- **Mock mode** (no keys): rule-based receptionist, scripted STT lines triggered
  by real VAD, and a murmur-tone TTS, all built on the same Pipecat base classes,
  so the full UI works end to end.

## 4. Phone calls (Twilio)

1. Expose port 7860 publicly, for example `ngrok http 7860` → `abc.ngrok.app`.
2. `make phone HOST=abc.ngrok.app` (runs `-t twilio -x abc.ngrok.app`).
3. In Twilio Console → your number → Voice → "A call comes in" →
   Webhook `https://abc.ngrok.app/` (HTTP POST).
4. Set `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` in `.env` so the bot can hang
   up cleanly when `end_call` runs.

The pipeline switches to 8 kHz automatically for phone calls. Phone mode
restricts the runner to Twilio, so run a second instance for the web demo if
you need both.

## 5. Production gaps (deliberately out of scope here)
- Real EHR/PM adapter (FHIR R4 Slot/Appointment, athena/eCW APIs).
- Auth on `/api/sessions*` and `/dashboard` (SSO), Postgres instead of SQLite.
- SMS confirmations (the agent says a text is sent; wire it to Twilio Messaging).
- Live warm transfer on phone calls (Twilio `<Dial>` via the call SID).
- An eval suite of scripted calls covering emergencies, identity edge cases and
  prompt injection, run on every prompt or model change.

## Sources
- Pipecat 1.12 service defaults (installed package) and examples (`v1.12.0` tag)
- [Healthcare AI voice agent market, May 2026](https://www.getprosper.ai/blog/ai-voice-agents-in-healthcare-market-size-trends)
- [Patient Prism: missed calls & revenue, 2026](https://www.patientprism.com/blog/missed-calls-medical-practice-revenue/)
- [MGMA: patient access priorities for 2026](https://www.mgma.com/mgma-stat/patient-access-priorities-for-2026)
- [Coval: best STT providers 2026](https://www.coval.ai/blog/best-speech-to-text-providers-in-2026-independent-benchmarks-and-how-to-choose/)
- [Deepgram: STT APIs 2026](https://deepgram.com/learn/best-speech-to-text-apis-2026)
- [TTS latency benchmark 2026](https://gradium.ai/content/tts-latency-benchmark-2026)
- [Inworld: realtime TTS benchmarks 2026](https://inworld.ai/resources/best-voice-ai-tts-apis-for-real-time-voice-agents-2026-benchmarks)
- [Cartesia: choosing a voice](https://docs.cartesia.ai/build-with-cartesia/capability-guides/choosing-a-voice)
- [HIPAA-compliant voice AI 2026](https://futureagi.com/blog/hipaa-compliant-voice-ai-build-test-deploy-2026/)
- [Assort Health funding (Fierce Healthcare)](https://www.fiercehealthcare.com/ai-and-machine-learning/assort-health-brings-total-funding-102m-four-months)
- [Hello Patient funding (Fierce Healthcare)](https://www.fiercehealthcare.com/health-tech/hello-patient-secures-225m-investors-bet-ai-voice-agent-growth)
