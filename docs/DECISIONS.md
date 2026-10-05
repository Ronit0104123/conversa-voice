# Architecture Decisions

## 1. Pipecat 1.12 framework
`PipelineWorker` + `WorkerRunner`, `LLMContext` with direct-function tools
(schemas generated from signatures and docstrings), VAD on the user aggregator.
RTVI is enabled automatically by the worker.

## 2. Cascaded pipeline, not speech-to-speech
STT → LLM → TTS with streaming at every stage. This gives auditable
transcripts, swappable vendors, deterministic tool guardrails and BAA coverage
per layer. Realtime speech-to-speech models remain an option for later.

## 3. Deepgram Flux owns turn-taking
Flux emits turn proposals, so the bot uses `ExternalUserTurnStrategies`. With
Nova-3 the default Smart Turn v3 strategy is used instead (`stt_owns_turns`).

## 4. Barge-in on, muted only where it hurts
Callers can interrupt any time, except during the opening greeting
(`MuteUntilFirstBotComplete`) and while a tool runs (`FunctionCallUserMute`),
so a cough can't cancel a booking mid-write.

## 5. Guardrails in tools, not prompts
Verification, slot provenance, double-booking and ownership checks are code.
The prompt explains the flow; the tools enforce it.

## 6. Single process, single port
The REST API is mounted on the Pipecat runner app (`app/server.py`).
`app/api/main.py` remains a standalone API app for tests and split deployments.

## 7. `auto` provider mode
Each service goes live when its key is present and falls back to a mock
otherwise, so the app always starts. `live` mode still hard-fails on missing keys.

## 8. SQLite (dev) → Postgres (prod)
Relational data (sessions → turns → metrics, patients → appointments). No
SQLite-specific types; a tiny forward-only column migration runs on startup.

## 9. PHI minimisation toward the browser
RTVI function-call reporting is `NAME` only; tools emit sanitised action cards.
List endpoints return first name and last initial only.
