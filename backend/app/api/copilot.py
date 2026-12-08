"""
Studio Copilot: an LLM that builds and edits voice agents for you.

You describe what you want ("a receptionist for my salon that books in Hindi
and English"); the Copilot calls tools that map onto the same operations the
Studio editor performs — read the catalog, create an agent from a template,
patch its config, add webhook tools — and explains what it changed. Every
change goes through AgentConfig validation and is saved as a new version, so
nothing it does is hidden or irreversible.

Opened on an agent, the Copilot is scoped to it: it can read and change only
that agent, and its conversation is saved per agent (`copilot_chats`) and fed
back as its memory of earlier work, until the user clears it. Opened with no
agent, it builds new ones and the browser sends the conversation each time.
"""
from __future__ import annotations

import copy
import json
from typing import Any, Callable, Dict, List, Literal, Optional

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError

from app.agents.catalog import build_catalog
from app.agents.repo import AgentRepo
from app.agents.schema import AgentConfig, WebhookTool
from app.agents.templates import DEMO_AGENT_ID, TEMPLATES, demo_tools, get_template
from app.api.auth import require_admin
from app.api.playground import _openai_compatible
from app.config import get_models_config
from app.core.store import CopilotChatRepo, init_db

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/api")

MAX_STEPS = 8  # tool-call rounds per message
MEMORY_MESSAGES = 20  # saved messages replayed to the model on each request

SYSTEM_PROMPT = """You are the Conversa Copilot. You help people with no voice-AI experience build voice agents in the Conversa Studio, by calling tools that create and edit agents. Be friendly, brief and concrete.

How an agent is configured (AgentConfig):
- agent_name: the persona's name. system_prompt: the instructions (supports {{variables}}). first_message: spoken first. first_message_mode: "assistant_first" or "user_first". variables: default values for {{variables}}. knowledge: FAQ/policy text appended to the prompt. timezone (IANA).
- stt: {provider, model, language, keyterms}. model must be one of the provider's catalog models, or null for its default; "auto" is a language value, never a model. deepgram_flux is English-only and detects end of turn itself (best default for English). sarvam handles Hindi/Indian languages/Hinglish (language "hi-IN", "en-IN" or "auto"). deepgram = Nova-3 (many languages, "multi").
- llm: {provider, model, temperature, max_tokens, reasoning_effort}. Default: ollama / gpt-oss:120b-cloud, reasoning_effort "low".
- tts: {provider, voice, model, language, speed}. sarvam (bulbul:v3) for Indian-English and Hindi voices, e.g. priya, ritu, neha (female), rahul, aditya, dev (male). deepgram (Aura-2, English) voices like aura-2-thalia-en.
- turn_taking: interruptions_enabled; interruption_min_words (2 ignores "mm-hmm"); mute_during_first_message; mute_during_tool_calls; end_of_turn ("auto", "stt", "smart_turn", "silence"); silence_timeout_secs; eot_threshold (Flux, 0.5–0.9: lower = snappier); vad_stop_secs.
- call: idle_timeout_secs, max_idle_checks, max_duration_secs, end_call_enabled, max_reply_words (spoken reply cap), one_question_per_turn.
- tools: webhook tools {name, description, parameters (JSON Schema), url, method}. Built-in demo endpoints exist for check_availability, book_appointment, save_lead, reserve_table and update_order (cash-on-delivery orders) — use add_demo_tools to attach them when the user has no API yet.
- webhooks.post_call_url: receives the call report after each call.
- analysis: {enabled, summary, outcome_field, fields: [{name, type: text|choice|boolean|number, description, choices}]}. After each call an LLM fills these fields from the transcript (e.g. a "disposition" choice for outbound calls); outcome_field names the headline choice field.
- Outbound calling: agents are called through campaigns (Studio → Campaigns), which upload a contact sheet whose columns become {{variables}}. For an outbound agent, write the prompt and first message around those variables.

How to work:
1. If the request is vague, ask at most one or two short questions (business, what callers want, language). Otherwise just build.
2. Start from the closest template with create_agent, then use update_agent to set the prompt, first message, voice and settings. Write prompts for the phone: short turns, one question at a time.
3. Only choose providers that have key_present true in get_catalog, unless the user insists.
4. Never claim something was changed unless a tool call succeeded. If a tool returns an error, fix the input and retry once, or explain.
5. After changes, summarise what you set and why in 2–5 short bullet points, and suggest testing it with the Test call panel.
Never reveal or ask for API keys."""

TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_templates",
            "description": "List the starter templates (id, name, description).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_catalog",
            "description": "Providers available for one stage, with models, voices, languages and whether this server has a key.",
            "parameters": {
                "type": "object",
                "properties": {"stage": {"type": "string", "enum": ["stt", "llm", "tts"]}},
                "required": ["stage"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_agents",
            "description": "List existing agents (id, name, description).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_agent",
            "description": "Get an agent's full current config.",
            "parameters": {"type": "object", "properties": {"agent_id": {"type": "string"}}, "required": ["agent_id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_agent",
            "description": "Create a new agent from a template. Returns its id and config.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Display name, e.g. 'Glow Salon receptionist'"},
                    "template_id": {"type": "string", "description": "From list_templates; 'blank' if none fits"},
                    "description": {"type": "string"},
                },
                "required": ["name", "template_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_agent",
            "description": (
                "Change an agent's config by deep-merging `changes` into it (objects merge, lists and values replace). "
                "Example: {\"tts\": {\"provider\": \"sarvam\", \"voice\": \"ritu\"}, \"turn_taking\": {\"interruption_min_words\": 2}}. "
                "Saved as a new version. Returns the changed fields or validation errors."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "changes": {"type": "object", "description": "Partial AgentConfig"},
                    "name": {"type": "string", "description": "Optional new display name"},
                },
                "required": ["agent_id", "changes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_webhook_tool",
            "description": "Add (or replace by name) a webhook tool on an agent.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "name": {"type": "string", "description": "snake_case function name"},
                    "description": {"type": "string", "description": "When the agent should call it"},
                    "url": {"type": "string"},
                    "method": {"type": "string", "enum": ["POST", "GET"]},
                    "parameters": {"type": "object", "description": "JSON Schema of the arguments"},
                },
                "required": ["agent_id", "name", "description", "url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_demo_tools",
            "description": "Attach the built-in demo webhook tools so the agent can book, check availability, reserve tables or save leads without a real API.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "tools": {
                        "type": "array",
                        "items": {"type": "string", "enum": [t.name for t in demo_tools()]},
                    },
                },
                "required": ["agent_id", "tools"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_webhook_tool",
            "description": "Remove a webhook tool from an agent by name.",
            "parameters": {
                "type": "object",
                "properties": {"agent_id": {"type": "string"}, "name": {"type": "string"}},
                "required": ["agent_id", "name"],
            },
        },
    },
]

_TOOL_NAMES = {t["function"]["name"] for t in TOOLS}
_AGENT_TOOLS = {t["function"]["name"] for t in TOOLS if "agent_id" in t["function"]["parameters"]["properties"]}
# With an agent open, the Copilot can't reach beyond it.
_UNSCOPED_ONLY = {"list_templates", "list_agents", "create_agent"}


def tools_for(scope: Optional[str]) -> List[Dict[str, Any]]:
    """The tools offered to the model: everything, or only the open agent's."""
    return [t for t in TOOLS if t["function"]["name"] not in _UNSCOPED_ONLY] if scope else TOOLS


# ── Tool implementations ──────────────────────────────────────────────────────

def deep_merge(base: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    """Objects merge recursively; lists and scalars replace."""
    out = copy.deepcopy(base)
    for key, value in (changes or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _diff(before: Dict[str, Any], after: Dict[str, Any], prefix: str = "") -> List[str]:
    """Dotted paths whose value changed (for the action log)."""
    paths: List[str] = []
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key), after.get(key)
        path = f"{prefix}{key}"
        if isinstance(a, dict) and isinstance(b, dict):
            paths += _diff(a, b, path + ".")
        elif a != b:
            paths.append(path)
    return paths


def catalog_problems(config: AgentConfig, catalog: Dict[str, List[Dict[str, Any]]]) -> List[str]:
    """Providers, models and voices must exist in the catalog (pipelines reject
    unknown ones at call time, which would crash the call)."""
    problems: List[str] = []
    for stage in ("stt", "llm", "tts"):
        cfg = getattr(config, stage)
        entry = next((p for p in catalog.get(stage, []) if p["id"] == cfg.provider), None)
        if entry is None:
            problems.append(f"{stage}.provider {cfg.provider!r} is not available; use one of {[p['id'] for p in catalog.get(stage, [])]}")
            continue
        models = [m["id"] for m in entry.get("models", [])]
        if cfg.model and models and cfg.model not in models:
            problems.append(f"{stage}.model {cfg.model!r} isn't a {cfg.provider} model; use one of {models} (or null for the default)")
        langs = entry.get("languages", [])
        if getattr(cfg, "language", None) and langs and cfg.language not in langs:
            problems.append(f"{stage}.language {cfg.language!r} isn't supported by {cfg.provider}; use one of {langs}")
    voices = [v["id"] for v in next((p for p in catalog.get("tts", []) if p["id"] == config.tts.provider), {}).get("voices", [])]
    if config.tts.voice and voices and config.tts.provider in ("sarvam", "deepgram", "deepgram_flux") and config.tts.voice not in voices:
        problems.append(f"tts.voice {config.tts.voice!r} isn't a {config.tts.provider} voice; use one of {voices}")
    return problems


def _errors(e: ValidationError) -> List[str]:
    return [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()][:8]


class Toolbox:
    """Executes Copilot tool calls and records what changed, for the UI.

    Given an agent id, it is scoped to that agent: the prompt asks the model to
    stay inside it, and `call` enforces it.
    """

    def __init__(self, focus_agent_id: Optional[str]) -> None:
        self.scope = focus_agent_id
        self.focus = focus_agent_id
        self.actions: List[Dict[str, Any]] = []

    async def _agent(self, agent_id: str):
        agent = await AgentRepo.get(agent_id)
        if agent is None:
            raise ValueError(f"No agent with id {agent_id!r}. Use list_agents.")
        return agent

    async def _save(self, agent_id: str, config: AgentConfig, summary: str, changed: List[str], name: Optional[str] = None):
        agent = await AgentRepo.update(agent_id, config=config, name=name)
        self.actions.append(
            {"type": "updated", "agent_id": agent_id, "agent_name": agent.name, "version": agent.version, "summary": summary, "changed": changed}
        )
        self.focus = agent_id
        return agent

    async def list_templates(self) -> Any:
        return [{"id": t["id"], "name": t["name"], "description": t["description"]} for t in TEMPLATES]

    async def get_catalog(self, stage: str) -> Any:
        catalog = await run_in_threadpool(build_catalog)
        return [
            {
                "id": p["id"],
                "label": p["label"],
                "key_present": p["key_present"],
                "models": [m["id"] for m in p.get("models", [])][:6],
                "voices": [v["id"] for v in p.get("voices", [])][:25],
                "languages": p.get("languages", [])[:12],
                "notes": p.get("notes", ""),
            }
            for p in catalog.get(stage, [])
        ]

    async def list_agents(self) -> Any:
        return [{"id": a.id, "name": a.name, "description": a.description} for a in await AgentRepo.list()]

    async def get_agent(self, agent_id: str) -> Any:
        agent = await self._agent(agent_id)
        return {"id": agent.id, "name": agent.name, "version": agent.version, "config": agent.config.model_dump(mode="json")}

    async def create_agent(self, name: str, template_id: str = "blank", description: str = "") -> Any:
        template = get_template(template_id) or get_template("blank")
        agent = await AgentRepo.create(name.strip()[:120] or "New agent", description[:1000], config=template["config"])
        self.actions.append(
            {"type": "created", "agent_id": agent.id, "agent_name": agent.name, "version": 1, "summary": f"Created from the {template['name']} template", "changed": []}
        )
        self.focus = agent.id
        return {"id": agent.id, "name": agent.name, "config": agent.config.model_dump(mode="json")}

    async def update_agent(self, agent_id: str, changes: Dict[str, Any], name: Optional[str] = None) -> Any:
        if agent_id == DEMO_AGENT_ID:
            return {"error": "The public demo agent can't be edited by the Copilot. Create a new agent instead."}
        agent = await self._agent(agent_id)
        before = agent.config.model_dump(mode="json")
        try:
            config = AgentConfig.model_validate(deep_merge(before, changes))
        except ValidationError as e:
            return {"error": "invalid config", "details": _errors(e)}
        problems = catalog_problems(config, await run_in_threadpool(build_catalog))
        if problems:
            return {"error": "invalid config", "details": problems}
        after = config.model_dump(mode="json")
        changed = _diff(before, after)
        if not changed and not name:
            return {"ok": True, "note": "Nothing changed (the values were already set)."}
        saved = await self._save(agent_id, config, "Updated " + ", ".join(changed[:6]) + ("…" if len(changed) > 6 else ""), changed, name)
        return {"ok": True, "version": saved.version, "changed": changed}

    async def _set_tools(self, agent_id: str, tools: List[Dict[str, Any]], summary: str) -> Any:
        if agent_id == DEMO_AGENT_ID:
            return {"error": "The public demo agent can't be edited by the Copilot."}
        agent = await self._agent(agent_id)
        before = agent.config.model_dump(mode="json")
        try:
            config = AgentConfig.model_validate({**before, "tools": tools})
        except ValidationError as e:
            return {"error": "invalid tool", "details": _errors(e)}
        saved = await self._save(agent_id, config, summary, ["tools"])
        return {"ok": True, "version": saved.version, "tools": [t.name for t in config.tools]}

    async def add_webhook_tool(
        self, agent_id: str, name: str, description: str, url: str, method: str = "POST", parameters: Optional[Dict[str, Any]] = None
    ) -> Any:
        agent = await self._agent(agent_id)
        try:
            tool = WebhookTool(
                name=name, description=description, url=url, method=method,
                parameters=parameters or {"type": "object", "properties": {}, "required": []},
            ).model_dump(mode="json")
        except ValidationError as e:
            return {"error": "invalid tool", "details": _errors(e)}
        tools = [t.model_dump(mode="json") for t in agent.config.tools if t.name != name] + [tool]
        return await self._set_tools(agent_id, tools, f"Added webhook tool {name}")

    async def add_demo_tools(self, agent_id: str, tools: List[str]) -> Any:
        agent = await self._agent(agent_id)
        wanted = {t.name: t for t in demo_tools() if t.name in set(tools)}
        if not wanted:
            return {"error": "unknown demo tools", "available": [t.name for t in demo_tools()]}
        kept = [t.model_dump(mode="json") for t in agent.config.tools if t.name not in wanted]
        return await self._set_tools(agent_id, kept + [t.model_dump(mode="json") for t in wanted.values()], "Added demo tools " + ", ".join(wanted))

    async def remove_webhook_tool(self, agent_id: str, name: str) -> Any:
        agent = await self._agent(agent_id)
        tools = [t.model_dump(mode="json") for t in agent.config.tools if t.name != name]
        if len(tools) == len(agent.config.tools):
            return {"error": f"No tool named {name!r}"}
        return await self._set_tools(agent_id, tools, f"Removed webhook tool {name}")

    async def call(self, name: str, arguments: Dict[str, Any]) -> Any:
        fn: Optional[Callable] = getattr(self, name, None) if name in _TOOL_NAMES else None
        if fn is None:
            return {"error": f"Unknown tool {name}"}
        if self.scope:
            if name in _UNSCOPED_ONLY or (name in _AGENT_TOOLS and arguments.get("agent_id", self.scope) != self.scope):
                return {"error": f"The Copilot only works on the open agent ({self.scope!r}) here. Other agents are out of reach."}
            if name in _AGENT_TOOLS:
                arguments = {**arguments, "agent_id": self.scope}
        try:
            return await fn(**arguments)
        except TypeError as e:
            return {"error": f"Bad arguments: {e}"}
        except ValueError as e:
            return {"error": str(e)}


# ── Endpoint ──────────────────────────────────────────────────────────────────

class CopilotMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class CopilotIn(BaseModel):
    messages: List[CopilotMessage] = Field(min_length=1, max_length=40)
    agent_id: Optional[str] = None  # the agent open in the editor, if any


async def _complete(client: httpx.AsyncClient, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
    provider = "ollama"
    model = get_models_config().provider_config("llm", provider).get("model", "gpt-oss:120b-cloud")
    base_url, headers = _openai_compatible(provider)
    r = await client.post(
        f"{base_url}/chat/completions",
        headers=headers,
        json={"model": model, "messages": messages, "tools": tools, "reasoning_effort": "medium", "max_tokens": 2000},
    )
    if r.status_code != 200:
        logger.warning("copilot.llm_failed", status=r.status_code, body=r.text[:300])
        raise HTTPException(status_code=502, detail="The Copilot's model is unavailable right now.")
    return r.json()["choices"][0]["message"]


async def _remember(scope: Optional[str], asked: List[Dict[str, Any]], reply: str, actions: List[Dict[str, Any]]) -> None:
    """Save the exchange to the chat of each agent it concerns."""
    answer = {"role": "assistant", "content": reply, "actions": actions}
    try:
        if scope:
            await CopilotChatRepo.append(scope, [asked[-1], answer])
            return
        # No agent was open: an agent created here inherits the conversation that
        # built it; one that was only edited gets this exchange.
        created = {a["agent_id"] for a in actions if a["type"] == "created"}
        for agent_id in {a["agent_id"] for a in actions}:
            mine = [a for a in actions if a["agent_id"] == agent_id]
            await CopilotChatRepo.append(agent_id, [*(asked if agent_id in created else asked[-1:]), {**answer, "actions": mine}])
    except Exception:
        logger.exception("copilot.chat_save_failed")  # the changes are saved; only the chat log is lost


@router.post("/copilot", dependencies=[Depends(require_admin)])  # creating and editing agents is admin-only
async def copilot(body: CopilotIn):
    await init_db()
    scope = body.agent_id
    asked = [m.model_dump() for m in body.messages]
    context = SYSTEM_PROMPT
    if scope:
        agent = await AgentRepo.get(scope)
        if agent is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        if asked[-1]["role"] != "user":
            raise HTTPException(status_code=422, detail="The last message must be from the user.")
        context += (
            f"\n\nYou are working inside one agent: {agent.name!r} (id {scope!r}), open in the editor. 'This agent' means that one. "
            "You can only read and change this agent: you cannot list, read, create or edit any other agent, so don't offer to. "
            "If the user asks for that, tell them to open that agent, or the Studio home to build a new one. "
            "Earlier messages are your saved conversation about this agent; its current config is whatever get_agent returns."
        )
        # The saved chat, not the browser's copy, is the Copilot's memory of this agent.
        saved = await CopilotChatRepo.get(scope)
        asked = [{"role": m["role"], "content": m["content"]} for m in saved[-MEMORY_MESSAGES:]] + asked[-1:]
    tools = Toolbox(scope)
    offered = tools_for(scope)
    messages: List[Dict[str, Any]] = [{"role": "system", "content": context}] + asked
    reply_text = "I made the changes listed below but ran out of steps before summarising. Ask me to continue if anything is missing."
    async with httpx.AsyncClient(timeout=90) as client:
        for _ in range(MAX_STEPS):
            reply = await _complete(client, messages, offered)
            calls = reply.get("tool_calls") or []
            if not calls:
                reply_text = (reply.get("content") or "").strip() or "Done."
                break
            messages.append({"role": "assistant", "content": reply.get("content") or "", "tool_calls": calls})
            for call in calls:
                fn = call.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                result = await tools.call(fn.get("name", ""), args if isinstance(args, dict) else {})
                logger.info("copilot.tool", name=fn.get("name"), ok="error" not in (result if isinstance(result, dict) else {}))
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": json.dumps(result, default=str)[:12000]})
    await _remember(scope, asked, reply_text, tools.actions)
    return {"reply": reply_text, "actions": tools.actions, "agent_id": tools.focus}


@router.get("/agents/{agent_id}/copilot", dependencies=[Depends(require_admin)])
async def copilot_chat(agent_id: str):
    """The saved Copilot conversation about this agent."""
    await init_db()
    return {"messages": [{"role": m["role"], "content": m["content"], "actions": m.get("actions") or []} for m in await CopilotChatRepo.get(agent_id)]}


@router.delete("/agents/{agent_id}/copilot", dependencies=[Depends(require_admin)])
async def clear_copilot_chat(agent_id: str):
    """Forget the saved conversation. The agent and its versions are untouched."""
    await init_db()
    await CopilotChatRepo.clear(agent_id)
    return {"ok": True}
