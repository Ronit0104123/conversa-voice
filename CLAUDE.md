# Conversa voice agents

This is the Git root. The parent folder also contains sample audio. See README.md for setup, docs/ARCHITECTURE.md for detailed flows, docs/DECISIONS.md for design history and docs/CASE_STUDY.md for the dental agent comparison. See docs/VOICE_EVALUATION.md for measured failures and retests.

## Run and verify

- Use Python 3.11+ with uv in backend/ and npm in frontend/. Run `make setup` once and `make dev` for Next.js at http://localhost:3000/studio and the Pipecat API at http://localhost:7860/api/health.
- `make test` runs pytest. For focused work use `cd backend && uv run pytest -q tests/test_voice_tests.py`. Tests ignore provider keys, use a unique temporary Mongo database and drop it at session end. Mark database tests with `@pytest.mark.db` so they skip when Mongo is unreachable. Check skip counts.
- `make lint` runs ESLint and TypeScript. `make build` compiles Next.js. Read frontend/AGENTS.md and the relevant guide under frontend/node_modules/next/dist/docs/ before frontend edits.
- GitHub Actions (.github/workflows/ci.yml) checks every pull request into main: pytest against a MongoDB service with no database tests skipped, the smoke test with mock providers, and ESLint, TypeScript and the Next.js build. Merge only when `CI passed` is green. Live evals run only with the `run-live-evals` label or by hand. `make ci` runs the same checks locally except the smoke test. Work on a branch and merge through a pull request. `make hooks`, part of `make setup`, installs a pre-push hook that blocks direct pushes to main. The repo is private on a free plan, so GitHub cannot enforce this itself.
- `make smoke` needs a running backend. It exercises HTTP, agent CRUD, WebRTC audio, a typed turn, persistence and FLAC retrieval. Use a throwaway database for smoke tests. A real web call enters quality metrics.
- Root .env supplies Mongo and provider credentials. Keep secrets and recordings out of source control. With PROVIDER_MODE=auto missing keys fall back to mocks. Confirm live modes in logs for speech tests. Startup runs recording retention. Isolate the recording directory too when testing retention.

## Where to change things

Paths below are relative to backend/ unless specified.

| Area | Entry points and constraints |
| --- | --- |
| Agent definition | app/agents/schema.py is the Pydantic contract. Update frontend/src/lib/types.ts and editor defaults when fields change. app/agents/templates/ seeds new agents. Saved agents and versions live in Mongo, so editing a template leaves existing agents unchanged. |
| Prompt | app/agents/prompting.py renders built-ins, agent defaults, then call overrides. The agent's local calendar, knowledge, tools and platform rules are added at runtime. Write Hindi in Devanagari and English in Latin script. |
| Calls | app/server.py mounts the API on Pipecat. app/bot.py resolves an agent and builds a fresh pipeline per call. app/services.py and config/models.yaml select Deepgram Nova-3 Hindi, OpenAI GPT-4.1 mini and Azure hi-IN. Input is 16 kHz for web and simulated calls, 8 kHz for phone calls. |
| Speech | app/agent/sanitizer.py filters incoming transcripts and trims outgoing replies. app/agents/turns.py maps VAD, Smart Turn, silence, mute and interruption settings. An explicit stop command can bypass the word count when interruptions are on. app/agents/speculation.py starts the reply at VAD stop and keeps it only if the final transcript matches. app/agent/deepgram_stt.py ends the turn when Deepgram's finalize answer arrives. app/agents/early_pause.py finalizes and speculates at a 0.1 s pause. app/agent/prepared_speech.py replays remembered Azure clips. app/agent/acknowledge.py says a short "जी," while an LLM reply is written, only to a caller waiting for an answer. app/agent/first_clause.py and azure_tts.py handle streaming and warm-up. Use raw PCM. Release SDK callbacks before interpreter shutdown. |
| Tools | app/agent/tools.py registers webhooks and guards end_call. app/agent/order_privacy.py intercepts common wrong-recipient denials before the order model. app/agent/fillers.py handles waiting messages. app/api/demo_tools/local.py routes configured demo URLs in process. Other tools make real requests, including in evals. An HTTP 200 can still carry an application error. |
| Storage | app/core/store.py initializes the async Mongo client, indexes and demo. app/agents/repo.py versions configs. app/core/call_record.py checkpoints calls. app/agent/post_call.py runs flags, analysis, optional webhook and second listen. |
| Quality | app/quality/turn_log.py records VAD spans, predictions, replies and tools. flags.py applies heuristics. turn_replay.py and turn_tuning.py compare settings. asr_metrics.py normalizes numbers for WER and entity scoring. app/recording/sync.py maps call clock to stereo FLAC positions, caller left and agent right. |
| HTTP and Studio | app/api/routes.py, auth.py and evals.py. ADMIN_TOKEN protects writes and recordings. PUBLIC_STUDIO enables read-only browsing. Frontend API and types live in frontend/src/lib/, call widgets in frontend/src/components/voice/ and editor, tests and quality views in frontend/src/components/studio/. |

## Test a change

Run these from backend/. Live evals use provider credits. Check tool URLs before testing a custom agent. Test calls use channel `test`, excluded from review, training datasets and quality aggregates. They skip the post-call webhook and second pass.

- Text behavior and tools — `uv run python -m app.evals evals/cod_confirmation.yaml --runs 1 --only confirms wrong_person --min-pass-rate 1`. The other starter suites cover leads, appointments, restaurants and support. Reports go under data/evals/. Set a pass threshold for CI.
- Outbound calls — `uv run python -m app.evals evals/outbound/benefits_verification.yaml`. A scripted counterparty (menu, hold, rep) replaces the persona, its words are kept as `ground_truth`, and `expect.rubric` items are judged pass, needs_review or fail. Only pass counts. Text runs only. `uv run python -m app.evals.generate_counterparties 50 "<brief>"` writes script files to evals/counterparties/ for `counterparty: {fixture: <name>}`. Run it by hand only and review the files. Eval runs must never call it.
- Current saved versions — use Studio Tests or POST `/api/agents/{id}/evals/runs` with `{"mode":"voice","runs":1}`. Poll GET `/api/evals/runs/{run_id}`. Suites and run reports are stored per agent. The dental v1 comparison agent is intentionally frozen. Compare drafts in app/evals/improve.py before applying a new version.
- Scripted calls — `uv run python -m app.evals evals/stress/cod.yaml --voice --runs 1`. Use `lines` for exact words, `|` for pauses, an empty string for silence, `opens_with` for greeting overlap and `interrupt` to cut into a reply. Studio voice runs honor those fields. Text runs use the persona.
- Controlled audio — `uv run python -m scripts.voice_stress --agent demo --only clean pause_short barge_in noise_10db`. Omit --only for the full set. These short probes deliberately disconnect after the response window. They measure recognition and timing, not task completion.
- Debug a failure by comparing the scripted input, recognized user lines, turn log, audio and tool results for the same call ID. A split turn is a warning. Verify whether the agent actually spoke over the caller. Check digit sequences and negations separately from overall WER. Verify fixes with the same inputs before changing defaults.
