# Architecture decisions

## 1. Pipecat 1.12 as the runtime
`PipelineWorker` + `WorkerRunner`, `LLMContext` with registered functions, VAD
and turn strategies on the user aggregator, RTVI enabled by the worker. Pipecat
gives us every provider, WebRTC and telephony transports, and Smart Turn
without owning that code. We build the product layer on top: agent configs,
the Studio, call records and tools.

## 2. Cascaded pipeline, not speech-to-speech
STT → LLM → TTS, streaming at every stage. Each stage is swappable per agent,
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

## 5b. A Copilot instead of a separate agent framework
The Studio Copilot is a plain tool-calling loop on the same LLM, whose tools
map onto the editor's own operations (create from template, patch config, add
webhook tools). It needs no memory store of its own: the agent document is the
state, every change is validated against `AgentConfig` and the provider catalog
(so it can't save a model or voice that would crash a call), and each change is
a new version you can inspect.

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
a chance to answer. Prompts explain behaviour; code enforces the parts that
must never fail.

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
