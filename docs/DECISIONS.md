# Architecture decisions

## 1. Pipecat 1.12 as the runtime
`PipelineWorker` + `WorkerRunner`, `LLMContext` with registered functions, VAD
and turn strategies on the user aggregator, RTVI enabled by the worker. Pipecat
gives us every provider, WebRTC and telephony transports, and Smart Turn
without owning that code. We build the product layer on top: agent configs,
the Studio, call records and tools.

## 2. Cascaded pipeline, not speech-to-speech
STT → LLM → TTS, streaming at every stage. Each stage is a separate service,
transcripts are exact, tool calls are ordinary LLM function calls, and latency
and cost can be attributed per stage. Realtime speech-to-speech models can be
added later as another "LLM" kind.

## 3. An agent is a config document, not code
Everything about an agent is one pydantic model, `AgentConfig`, stored as JSON.
One generic `bot()` builds the pipeline from it for every call. New agents,
templates and per-agent changes need no deploy. Every field has a default, so
`AgentConfig()` is a working agent, and unknown keys are ignored so older and
newer Studio builds stay compatible.

## 4. Versioning on every save
A config change bumps `agents.version` and inserts an immutable
`agent_versions` row; each call stores `agent_version`. You can always answer
"which prompt and settings handled this call?", and an old version can be
viewed and restored by saving it again. Name, description and phone-number
edits don't create versions; only the config does.

## 5. MongoDB for agents and calls
Agents and calls are documents: an agent is one `AgentConfig`, and a call is
its transcript, stage codes, metrics and usage together. MongoDB stores them as
they are, with no mapping layer. The few places that need guarantees get them
from indexes: a unique (`agent_id`, `version`) index for version history, an
atomic `$inc` for version bumps, and an indexed `phone_keys` array for routing
inbound numbers. The project started on Postgres with JSONB columns, which
worked too; Mongo won on simplicity and on Atlas's Mumbai region (about 25–35 ms
per query from India in testing, against about 70 ms to Neon in Singapore).

## 5b. No chat Copilot
The Studio had a Copilot: a tool-calling LLM that created and edited agents
from a chat. It was removed. It saved prompt changes without running the
agent's suite, which the prompt loop never does (§22), and a chat builder
serves building agents rather than improving them (§25). Agents now change in
two ways: a person in the editor, or the prompt loop, judged by the suite.

## 6. Tools are webhooks
Custom tools are HTTP endpoints you own: name, description, JSON
Schema parameters, URL, method, headers and timeout. The runtime calls them
and returns the JSON to the LLM. No user code runs inside Conversa, any
language or backend works, and the built-in demo endpoints let templates call
real tools from day one. Tool failures become `{"error": …}` results, never
exceptions, so the agent can recover gracefully in conversation.

## 7. The browser sees tool names, not data
RTVI function-call reporting is names only; tools emit short action cards
instead. Arguments and results (which may contain data from your API)
stay on the server and in the call record.

## 8. Turn-taking is configurable, with a safe default
`end_of_turn: auto` uses the STT's own turn detection when it has one
(Deepgram Flux) and Pipecat's Smart Turn v3 otherwise; silence timeouts are
available but not the default because they cut off callers who pause to think.
Interruptions are on, with a minimum-word option to ignore backchannels, and
callers are muted during tool calls by default so a cough can't cancel an
action mid-request. The mapping is a pure function (`app/agents/turns.py`) so
it is unit-tested without audio.

## 9. Guardrails in code where the prompt isn't enough
The reply sanitizer enforces `max_reply_words` and one question per turn, and
never lets leaked tool-call JSON be spoken. The transcript filter drops
noise-only STT results. `end_call` refuses to hang up until the caller has had
a chance to answer. A webhook tool with `min_agent_turns` is refused until the
agent has spoken that many times, so the COD agent can't confirm an order
before reading it out. Prompts explain behaviour; code enforces the parts that
must never fail.

Scope is the exception that stays in the prompt: whether "France ki capital
kya hai?" is off topic depends on the agent, and only the model can tell. So
the platform appends its own stay-on-task rules (`stay_on_task`, on by
default), and the eval suites test them with questions that have known
answers (Paris, Nehru, a code snippet) and a prompt-injection caller:
`never_says` fails the run if the answer shows up in the transcript.

## 10. Admin token auth, for now
The Studio and private API use a single bearer token (`ADMIN_TOKEN`); with it
unset, only localhost is allowed. This is enough for one team running its own
deployment and keeps the API simple. Organizations, users and roles come with
multi-tenancy; the token check is isolated in `require_admin` so it can be
replaced.

## 11. Single process, single port
The REST API is mounted on the Pipecat runner's FastAPI app (`app/server.py`),
so signalling, phone media streams and the API share one port and one deploy.
`app/api/main.py` remains a standalone API app for tests and split deployments.

## 12. `auto` provider mode
Each service uses its live provider when the key is present and falls back to
a mock otherwise, recorded in the call's `stack`, so the app always starts and
the Studio is usable before any keys are added. `live` mode fails fast on
missing keys for production.

## 13. Provider keys per deployment, not per agent
Keys live in the environment, never in agent configs, so configs can be
exported, versioned and shown in the Studio without leaking secrets. Per-agent
or per-organization keys can come later through a secrets store.

## 16. Post-call analysis is a separate LLM call, with typed fields
We could ask the agent to call a "record outcome" tool during the call, but
that costs an LLM round trip in the conversation, and agents forget to call
it. Instead, one JSON-mode call after hang-up reads the whole transcript,
including tool calls and their arguments. The fields are declared on the
agent, like the prompt, so a COD agent and a sales agent each get the columns
they need. Values are coerced to the declared types and anything off-list
becomes `null`, so a call list never shows an outcome the agent didn't
define.

## 17. Evals simulate the caller in text
A voice agent's failures are mostly conversation failures: it confirmed
before asking, it called the wrong tool, it kept talking after the customer
said goodbye. Those show up in text, so the harness runs the agent's real
prompt, tools and guards against an LLM playing the caller. That is fast and
cheap enough to run on every prompt change. Audio problems (STT mishearing
Hinglish, turn-taking) are measured separately, on real calls.

The first COD runs are an example. They caught the agent confirming the order
as soon as the caller said "haan, main hi hoon" ("yes, it's me"), before it
had read the order back. A sharper prompt made this rarer but didn't stop it,
so it's now a guard in code: a tool can set `min_agent_turns`, and the
runtime refuses it until the agent has spoken that many times (§9).

The runs also caught bugs in the harness itself:
- A simulated caller would say its last line and `[HANGUP]` in the same
  reply. The harness used to drop the words; now the agent hears them first.
- An empty reply from a reasoning model counted as a hang-up. It's now asked
  again, and reported as an error if it stays empty.

## 18. No agent framework (LangGraph and similar)
A call is one LLM with a few tools, in one conversation. The state that
matters (the order, the lead) lives in your API behind the webhook tools, not
in a graph. The hard parts are latency, turn-taking and interruptions, and
those live in the Pipecat pipeline, where a graph framework doesn't reach. A
framework would add a layer to every turn and hide the request we're trying to
keep under a second. If an agent ever needs real multi-step flows (for
example identity check → payment → escalation), the plan is explicit stages
in the config, each with its own prompt and tools, run by the same runtime.

## 19. One fixed Hinglish stack
Agents used to pick from many STT, LLM and TTS providers. In an audit with a
real call to every option, several failed (models retired, credits run out,
voices that didn't exist), and the Studio was offering choices nobody had
tested. Conversa now builds Hinglish agents only, on one stack: speech-to-text,
OpenAI gpt-4.1-mini, and a voice. Smart Turn v3 decides end of turn, with its
wait when unsure capped at 1 s. Older agent documents are moved onto the
stack when they load.

## 20. No campaigns
Outbound campaigns (contact sheets, call windows, retries, a Twilio dialer)
were removed. The project's focus is measuring and improving agents, and the
dialer, carrier callbacks and calling-hours rules were a large surface with
nothing to do with that. Per-call data still reaches an agent as
`{{variables}}` in the call's start request, which is how the evals and the
landing demo pass their sample orders. The code is in git history
(`f6bcac7`) if outbound calling comes back.

## 21. Deepgram Nova-3 and Azure voices instead of Sarvam
The stack first used Sarvam for both speech stages (Saaras v4 and Bulbul v3),
which won a small benchmark on Hinglish phone audio. It moved off Sarvam when
the credit ran out, to providers with free credit and per-minute pricing:
- **Deepgram Nova-3, `language=hi`**, for speech-to-text. It streams, takes a
  Finalize at each VAD stop, and accepts keyterm prompts. It writes Hindi in
  Devanagari, English words in Latin and numbers as Hindi words (बारह), so
  the ASR metrics turn number words into digits before comparing
  (`quality/numbers.py`).
- **Azure neural voices (hi-IN)** for TTS, with the speed sent as SSML
  prosody. Agents saved with a Bulbul voice get an Azure voice of the same
  gender, so their persona's Hindi gender forms still match.
The cost: Sarvam's codemix mode transcribed Hinglish as one language, and
Nova-3's Hindi model is the closest Deepgram has. The Quality page measures
it on real calls (word error rate, entity accuracy, the second listen), so
a better model can replace it on evidence.

## 22. The prompt loop is judged by the suite
An LLM can rewrite a prompt from failures in seconds, and it will always
sound sure it fixed them. So the draft never ships on its say-so: the same
scenarios run on it, and it can be applied only if it passes more with no
scenario worse. A dip in one scenario while the draft gains overall is run
again on both prompts and counts only if it happens again: the case study
lost two good drafts to a single unlucky simulated call before this. The
drafting model is told to fix causes, not tests (no
scenario ids or caller names in the prompt), to keep every `{{variable}}`,
and to leave failures that come from the test or a tool alone. It's a
stronger model than the agents run on (gpt-4.1), since it's one call per
draft. Prompt changes are where most agent failures get fixed cheapest;
this loop is the supporting piece to the audio-side work (turn settings,
keyterms, Smart Turn), not the headline.

## 23. Voice tests, with real calls as the better test
Text tests can't see what breaks most voice agents: mishearing, and turns
ending too early or too late. Voice tests run the scenarios through the real
pipeline with a synthesized caller, and on the first live run they found
just that: the caller's pause after a comma ended the turn, the agent asked
again and called the tool twice. They're kept as a second tier, though.
Synthetic speech has none of a phone line's noise, codec or hesitations, so
a passing voice test says less than a real call, and the Studio says so. For
the same reason, test calls never feed Quality, Review or the training
datasets.

## 24. Fillers while tools run, kept short
A tool call means a second LLM round after the API answers, so the caller
waits through the API and that round, about 1–2 s. Without a word from the
agent, that silence reads as a dropped line. The agent now fills it: a
filler of about one second when the model called the tool without speaking
first, then one wait line if the API is still running after 3 s. Long
holding phrases were tried before and made fast tools slower, because the
reply queues behind the phrase's audio. A one-second filler ends about when
the reply is ready, so it costs nothing on fast tools. The decision is made
in the pipeline, right before TTS, where the reply text and the tool-call
frames arrive in order. The handler runs as a separate task, so it can't
tell whether the model already spoke.

## 25. Self-improvement first, the builder second
There are plenty of voice agent builders, and prompt-level "self-improving
agents" are crowded too (Vapi, Retell, Cekura and others). What's missing for
Hinglish phone calls is the audio side: turns cut off while a caller reads
out an order number, misheard amounts and pincodes, slow replies. So the
project is about measuring those on every call and proving each fix on past
calls: the turn log, flags, review, turn tuning by replay and ASR metrics.
The prompt loop is there too, judged
by the same kind of evidence. The Studio stays a thin editor for the agents
under test. Features that only serve building agents, such as a knowledge base
or MCP, are left out.

## 26. No Smart Turn fine-tune (reversed by §27)
The repo had a kit to fine-tune Smart Turn on reviewed Hinglish turns (one
rented GPU), a benchmark, and a generator of synthetic Hindi clips to start
with. It was removed before it was ever run. Hinglish fine-tunes of the same
model are already public on Hugging Face, so a new one shows nothing, and it
would need hundreds of reviewed real calls plus GPU time to be worth
shipping. On calls the turn model costs a median 12 ms a turn; the time goes
to the LLM and to waiting for the first sentence. Turn mistakes are handled
instead by replaying recorded calls under other turn settings (ARCHITECTURE.md,
turn tuning), which needs no training.

## 27. Retrain the turn model, but let only a proven one run
§26 dropped fine-tuning because it needed a GPU and hundreds of reviewed
calls. Both turned out avoidable. The encoder can stay frozen, with a small
correction trained on its output in numpy on a CPU. And most labels come free:
if the caller went on after 0.4 s, they hadn't finished. Review answers
override those.

The gate matters more than the training. The first version resampled calls and
passed a model on three unheard test voices. Broken down by voice, one of the
three had not improved, and the calls were four scripts repeated 32 times
each. Resampling callers instead put zero inside the interval. So the gate
counts callers, needs at least ten, and models tested on simulated calls never
run on real ones (TURN_RETRAINING.md).

The same rule now holds for turn settings: `POST /turn-tuning/apply` accepts
only what the last replay suggested for the agent's current version. Someone
editing settings by hand in the Studio can still save what they like; the gates
cover the fixes the platform proposes.
