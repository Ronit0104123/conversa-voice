# Conversa: full project context

Written 22 December 2026 from the repository: code, git history, docs and the uncommitted working tree. It is meant to be pasted into another AI chat or given to a person who cannot see the code.

## 1. In one paragraph

Conversa is a personal project: **self-improving Hinglish voice agents** for e-commerce phone calls. The flagship is a **cash-on-delivery (COD) confirmation agent** that calls a customer before an order ships and confirms, cancels, reschedules or changes the address. The idea is that most voice agents fail on the audio side (cutting callers off, mishearing numbers, answering late), so every call is recorded and timed turn by turn, mistakes are flagged automatically, and each fix is tested before it ships.

- Repo: `Ronit0104123/conversa-voice` (private).
- History: 5 October 2026 to 18 December 2026, 76 commits, 3 merged pull requests.
- Size: about 13,000 lines of backend Python, 7,400 lines of tests, 8,600 lines of frontend code.
- Built by Ronit with AI coding assistants (commits are co-authored by Claude models; one unmerged branch by Grok Build).
- Not deployed anywhere that the repo records (no Dockerfile or hosting config). No real carrier or customer calls in any evaluation.

## 2. Stack

| Layer | Choice |
| --- | --- |
| Voice runtime | Pipecat 1.12, Python 3.11+, uv |
| API | FastAPI, mounted on the Pipecat runner; one process, port 7860 |
| Speech to text | Deepgram Nova-3, Hindi (`api.in.deepgram.com`) |
| LLM | OpenAI gpt-4.1-mini; gpt-4.1 drafts prompt fixes; gpt-4o-transcribe re-listens to calls |
| Text to speech | Azure neural voices, hi-IN |
| Turn detection | Silero VAD + Pipecat's bundled Smart Turn v3 (CPU) |
| Database | MongoDB (Atlas), PyMongo async client |
| Frontend | Next.js 16, React 19, Tailwind 4 |
| Transports | WebRTC in the browser; inbound Twilio phone calls |
| CI | GitHub Actions |

Without provider keys, `PROVIDER_MODE=auto` falls back to mock STT, LLM and TTS, so the app still runs.

## 3. How it works

### 3.1 An agent is a document, not code
`AgentConfig` (`backend/app/agents/schema.py`) holds persona, prompt with `{{variables}}`, knowledge, first message, voice, speed, keyterms, temperature, turn-taking, call rules, webhook tools, post-call webhook and post-call analysis fields. One generic `bot()` builds a fresh pipeline from it for every call. Every config change creates an immutable version, and each call records which version answered.

Templates: blank, COD confirmation, lead qualification, customer support, appointment booking, restaurant reservations, plus the public `demo` agent.

### 3.2 Pipeline
```
audio in -> Deepgram -> transcript filter -> VAD + turn strategies -> LLM + tools
-> reply sanitizer -> tool filler -> Azure TTS -> audio out -> recorder
```

### 3.3 Guardrails enforced in code
- Replies are cut at the first question or about 40 words; leaked JSON or markdown is never spoken.
- Noise-only transcripts are dropped.
- `end_call` refuses to hang up until the caller signs off, and waits for other tools in the same reply.
- `min_agent_turns`: the COD agent cannot update an order before reading it out.
- Order privacy: the stored address is kept from the model and greeting; wrong-recipient statements block order actions.
- Booking guard: no double booking within a call. Order changes are serialized per call.
- An HTTP 200 that carries an application error does not count as success.
- Stay-on-task and prompt-injection rules are appended to prompts.
- Hindi is written in Devanagari and English in Latin script; Hindi verb gender matches the voice.

### 3.4 Webhook tools
The agent calls your HTTP endpoints with JSON-Schema arguments. Built-in demo endpoints (check availability, book appointment, save lead, reserve table, update order) work with no external API. While a tool runs the agent says a short filler, then a "still checking" line after 3 s.

### 3.5 After each call
- **Recording:** stereo FLAC (caller left, agent right), written during the call, deleted after 30 days unless flagged.
- **Turn log:** when each side spoke, Smart Turn's verdicts, why each turn ended, the reply, tools, per-stage latency.
- **Flags (rules, no model):** `cut_off`, `late_end`, `talked_over`, `slow_reply`, `slow_tool`, `missed_speech`, `caller_correction`, `agent_asked_again`, plus `asr_mismatch` from the second listen.
- **Second listen:** gpt-4o-transcribe transcribes each caller turn again and flags disagreements.
- **Analysis:** one LLM call fills typed fields (for COD: disposition, cancel reason, new date, language, needs a human).
- Optional post-call webhook.

### 3.6 The improvement loop
1. **Review queue:** listen to flagged turns and label them. Labels become an ASR test set (Hugging Face audiofolder).
2. **Prompt loop:** run the agent's test suite; gpt-4.1 drafts a fix from the failures; the same scenarios run on the draft; it can be applied only if it passes more with no scenario worse. A single-scenario dip is rerun before it counts.
3. **Turn tuning by replay:** replay recorded calls under other VAD and wait settings, score cut-offs against waits, apply the best as a new version.
4. **ASR metrics:** word error rate and accuracy on numbers and names (Hindi number words normalised to digits); missed words are suggested as keyterms.
5. **Quality page:** flag rates and latency per agent version.

### 3.7 Testing tools built
- Text evals: an LLM plays the caller from a YAML persona against the real prompt and tools.
- Voice tests: the caller is synthesized and streamed in real time through the real pipeline.
- Scripted stress calls: 11 COD callers who each try to break the agent (talks over the greeting, bare "नहीं", changes their mind, pauses inside an address, one-word answers, cuts into a readout, silent at first, asks for Saturday, asks to repeat, and more).
- Audio probes (pauses, noise, barge-in, phone-rate audio), a latency checker, a smoke test with a real WebRTC call.
- Test calls use channel `test` and never enter quality numbers or datasets.

### 3.8 Website and Studio
- `/`: landing page with a live in-browser demo and measured latency.
- `/studio`: agent list and editor with a test-call panel, Calls, Tests, Quality, Review.
- Access: writes need `ADMIN_TOKEN`; `PUBLIC_STUDIO=1` allows read-only browsing with masked numbers.

## 4. How the project evolved

| Date (2026) | Stage |
| --- | --- |
| 5–10 Oct | Started as "AI front desk for healthcare": clinic voice agent, website, dashboard. Deepgram Flux + Ollama, then Postgres (Neon) and Sarvam speech. Added tool guards, noise filtering, short replies, auto hang-up, admin token. Median reply on real spoken calls went 3.7 s -> 2.6 s in one step. |
| 10 Oct | **Pivot** to a general voice-agent builder: agent config documents, Studio, webhook tools. Moved to MongoDB. All clinic code removed. Added a Studio Copilot and faster tool replies. |
| 8 Dec | Outbound campaigns (contact upload, Twilio dialer), post-call analysis, COD and lead agents, simulated-caller evals. |
| 9–10 Dec | **Pivot** to Hinglish-only on one fixed stack. Removed campaigns. Added recording, turn log, flags, review queue, datasets, quality page, turn tuning, ASR metrics, second listen. Moved from Sarvam to Deepgram Nova-3 + Azure (Sarvam credit ran out). Added test suites in the Studio, the prompt loop, voice tests, tool fillers. |
| 11 Dec | Removed the Copilot (it saved prompt changes without testing them). Fixed many test-bench bugs found by running the loop. |
| 14–15 Dec | Speak the first clause early, fixed silent greetings and macOS crashes, stress suite. Removed the Smart Turn fine-tuning kit before ever running it (public Hinglish fine-tunes exist; the model costs about 12 ms per turn). |
| 16 Dec | Faster barge-in, safer endings, CI added (PR #1). |
| 17–18 Dec | Latency work (PR #2 and PR #3). |
| 18 Dec | Further latency work, still **uncommitted**. |

### Things built and later removed
Healthcare product, Postgres, Sarvam, Studio Copilot, outbound campaigns and dialer, landing-page playground and provider benchmark, Smart Turn fine-tuning kit (with synthetic Hindi clip generator, 529 clips).

## 5. Improvements, with measured results

### 5.1 Latency
The goal moved from under 1.5 s to under 1.2 s, from the caller stopping to the agent's first sound.

Two different measurements exist and must not be mixed:
- **Runner:** detected end of caller speech to first agent audio frame. Can miss short answers.
- **Simulated line:** last audible caller sample to first audible agent sample.

Techniques:
- Speculative reply: send the transcript to the LLM at VAD stop, and even at a 0.1 s early pause; keep it only if the final transcript matches.
- Smart Turn run off the audio path; Deepgram Finalize at VAD stop, turn ends when the answer arrives.
- India Deepgram endpoint (halves that round trip).
- Speak the first clause without waiting for the sentence (~0.38 s).
- Warm Azure connection (TTS first audio 758 -> 234 ms in one call); trim Azure's leading silence; raw PCM.
- Remembered audio clips for fixed lines and short openings.
- End a finished sentence after 0.8 s even if Smart Turn says incomplete.
- Spoken receipts for verified order changes without a second LLM call; canned routine replies for the order flow.
- Filler starts as soon as the model names a tool.

| Milestone | Simulated line median | Runner median | Calls passing |
| --- | ---: | ---: | --- |
| PR #2 original code | 2.11 s | | 6/11 |
| PR #2 final (default 1.0 s wait cap, 3 rounds) | 1.52 s | | 21/33 |
| Parallel branch, baseline | (stereo estimate 2.14 s) | 1.80 s | 10/11 |
| Parallel branch, best three sweeps | (stereo estimate 1.31–1.41 s) | 0.93–1.24 s | 11/11 each |
| Merged build, `ea65779` (17 Dec) | 1.26 s (p95 2.71 s) | 1.15 s | 11/11, 93/93 checks |
| Uncommitted, sweep C (18 Dec) | **1.06 s** (p95 1.77 s) | **1.01 s** | 11/11, 93/93 checks |
| `main`, 3 more sweeps pooled (18 Dec) | **1.40 s** (95% interval 1.18–1.59, p95 3.11 s) | | 26/33 |
| Uncommitted, sweeps C, D and E pooled, with the optional Groq model | **1.03 s** (0.95–1.21, p95 1.97 s) | | 30/33 |

**Use the pooled rows.** The single sweeps above them were good runs. Half the replies on `main` are fixed lines that skip the LLM; the ones it writes take 1.7–2.1 s (`docs/LATENCY_EXPLAINED.md`).

Caveats: synthetic callers, no phone network, one passing sweep for the latest number, run-to-run noise of about ±0.1 s. Only 23 of 40 replies in sweep C were under 1.2 s; the longest was 2.07 s. Earlier sweeps A and B that day failed 3 of 11 calls each. gpt-4.1-mini's first token (0.6–0.8 s) is the floor.

Tried and rejected: OpenAI priority tier (no gain), a 0.6 s wait cap (more talk-overs), dropping the order ID from tool output and forcing serial tools (about 20 ms each), concurrent clip synthesis (played the wrong audio).

### 5.2 Turn-taking and speech
- Explicit stop words interrupt below the two-word minimum: stop time went from about 2.0 s to about 0.6–0.9 s.
- The greeting cannot be cancelled by a pickup "Hello?".
- Waits through dictated addresses and numbers, self-introductions, "thank you..." followed by more.
- Speech-start window cut to 100 ms so short Hindi answers are not missed.
- Fixed: agent going silent after a withdrawn tool speculation; silent greetings; dropped Azure connections causing a pause before most replies.
- ASR check (15 Dec, 87 words): 24% word error rate, 9/9 numbers correct. A later set (88 words): 25%, 15/15.

### 5.3 Prompt and behaviour: the dental case study
A dental receptionist agent built to test the loop (10 scenarios x 5 runs, about 880 simulated calls, 4 of 5 prompt versions drafted and judged by the loop):

| | v1 | v5 |
| --- | --- | --- |
| Simulated calls passed | 74% and 80% | 86% |
| Reschedule handled correctly | 0/10 | 4/5 |
| Hindi written in English letters | 2–5% | 0% |
| Voice calls passed | 1/4 | 4/4 |
| Voice latency p50 | 2.13 s | 2.15 s |
| Caller turns cut off | 34% | 39% |

Honest reading: a 9-point gain on 50 calls is suggestive, not proof. Much of v1's early 30–37% score was bugs in the test bench (shared calendar across calls, fixed English tool lines, simulated caller typing Hindi in English letters, LLM errors counted as failures). Nine such bugs were fixed. Prompt changes do not fix turn-taking or latency.

### 5.4 Reliability and quality
- Tests: 25 early unit tests grew to 679 at the merged build.
- Test results by stage: COD text evals 13/13; all five starter suites 32/32 on 17 Dec (other runs 29/32 to 31/32).
- CI: pytest with a real MongoDB, smoke test with a WebRTC call, ESLint, TypeScript, Next.js build. A pre-push hook blocks direct pushes to main.
- Updated Next.js 16.3.8 -> 16.5.2, clearing npm audit findings (2 critical, 1 high, 8 moderate).

## 6. State right now (22 December, updated 28 December)

**Update, 28 December.** The work in 6.2 is no longer uncommitted: it was merged to `main` after PR #4 (the quick "जी," in 6.3) and PR #5 (scripted counterparties for evals). 871 backend tests pass with MongoDB on. Its first live test passed 27/33 calls. After three fixes it passed 31/33, against 42/44 for PR #4, at a similar median (0.93 s against 0.97 s). That was one call short of the pass rule, and the owner chose to merge. See `docs/VOICE_LATENCY_2026-12-18.md`. Sections 6.1 to 6.3 describe 22 December.

### 6.1 Verified today
Backend tests on the current working tree: **665 passed, 54 skipped** (the skips are database tests; MongoDB was not reachable). Frontend lint and build and the live voice sweeps were not rerun.

### 6.2 Uncommitted work on `perf/voice-under-1200`
This exists only on disk. 25 modified files plus 3 new ones:
- `backend/app/agent/order_model.py`: optional Groq GPT-OSS 20B fast path for explicit order decisions, **off by default** (`GROQ_ORDER_FAST_PATH=1` + `GROQ_API_KEY`). It accepts only one exact tool call, times out at 1 s and falls back to OpenAI. It sends call context to Groq.
- Date guards: a reschedule must match the requested weekday; "कल आएगा ना?" is a question, not a reschedule; a cancelled order needs explicit reconfirmation; placeholder names cannot book.
- More prepared routine lines; inference can start on a complete order phrase before the final transcript.
- Requests to reveal the prompt are answered without the model; "end the call" is respected.
- Restaurant and support template wording.
- Tests for all of it, and `docs/VOICE_LATENCY_2026-12-18.md`.

### 6.3 Other unfinished work
- Branch `t3/latency-under-1-2` (separate worktree, uncommitted): a quick "जी," acknowledgment when the reply will be slow (`acknowledge.py`, off by default, with Studio settings).
- Branch `t3/reduce-voice-agent-latency` (commit `cec8304`, not merged): starts replies from the interim transcript.
- Local `main` is 8 commits behind `origin/main`.

## 7. Known gaps and weak points
1. **No real calls.** All results come from synthetic callers. Phone network delay is not included. The "improves from its own calls" loop has not been proven on real customer calls.
2. **Latency work may be overfitted** to the stock COD agent and its 11 scripted calls. Much of it is Hindi/English phrase matching, and some behaviour applies only when the prompt is exactly the stock one. It does not carry over to custom agents.
3. **Turn-model retraining works, but no retrained model has earned its way onto calls yet.** It was built on 22 December (not yet committed): `scripts/retrain_turn_model.py`, a benchmark on unheard callers and an enforced gate, which back the README and landing-page claim. The only data so far is simulated (7 voices), too few callers to pass. See `docs/TURN_RETRAINING.md`.
4. **Stale docs:** ARCHITECTURE.md lists audio evals as not built (they are) and lists benchmark/playground endpoints that were removed. The Groq option is not in README or ARCHITECTURE. The Makefile still prints a `/dashboard` URL (it redirects to `/studio`).
5. **No cost numbers:** every rate in `config/pricing.yaml` is empty, so calls show cost as unknown.
6. One shared admin token; no accounts or roles. Twilio is the only phone carrier, inbound only. No transfer to a human.
7. The repo is on a free plan, so GitHub cannot enforce branch protection.
8. Slow cases remain: combined address update and confirmation has taken about 7 s to give the substantive answer.

## 8. Run it

```bash
make setup   # install, create .env, install the git hook
make keys    # Deepgram, OpenAI, Azure Speech keys
make dev     # site on :3000, API on :7860
make test    # backend tests
make lint && make build
make smoke   # needs a running backend
make evals   # simulated-caller evals (uses OpenAI credits)
```
Needs `MONGODB_URI` in `.env`.

## 9. Where things are
- `backend/app/bot.py` per-call pipeline; `server.py` process entry
- `backend/app/agents/` schema, prompts, turns, speculation, templates
- `backend/app/agent/` tools, order guards, fillers, TTS/STT wrappers, sanitizer
- `backend/app/quality/` turn log, flags, review, tuning, ASR metrics
- `backend/app/evals/` text and voice tests, prompt loop
- `backend/app/api/`, `core/`, `recording/`, `analysis/`
- `frontend/src/` landing, Studio, call widgets
- `docs/` ARCHITECTURE, DECISIONS, CASE_STUDY, VOICE_EVALUATION, latency reports
