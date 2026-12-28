"""
Text-only simulated calls: an LLM plays the caller (or a fixed script does,
app/evals/counterparty.py), the agent runs on its real prompt and tools, and
we keep a transcript in the same shape as a live call's, so post-call analysis
runs on it unchanged.

What matches a live call: the rendered system prompt and first message, the
webhook tools (really called), "say" replies that skip the second LLM round,
the end_call guard, and the reply trimming the speech sanitizer applies.
What doesn't: no audio, so no speech recognition errors, interruptions or
voice latency. Those are measured on real calls.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

from app import llm
from app.agent.booking import BookingGuard
from app.agent.order_privacy import private_reply, protected_customer
from app.agent.sanitizer import clean_chunk, limit_reply
from app.agent.order_replies import local_receipts
from app.agent.state import OrderUpdates
from app.agent.tools import (
    agent_turns, caller_is_done, closing_words, guarded_webhook, mutual_goodbye, too_early, transcript_arguments,
)
from app.agents.prompting import agent_date, builtin_variables, call_variables, render_first_message, render_system_prompt
from app.agents.schema import AgentConfig
from app.evals.counterparty import ScriptedCounterparty
from app.evals.scenarios import Counterparty

ChatFn = Callable[..., Awaitable[llm.ChatResult]]

HANGUP = "[HANGUP]"
# The caller model occasionally returns no text; ask again this many times in all.
CALLER_ATTEMPTS = 3


def _words(caller_reply: str) -> str:
    return caller_reply.replace(HANGUP, "").strip()
MAX_TOOL_ROUNDS = 3

CALLER_RULES = """You are role-playing a person on a phone call, to test a voice agent. Stay in character.

Who you are and what you want:
{persona}

Rules:
- Reply with only the words you say out loud: usually one short sentence, like a real phone call.
- If your persona specifies English, speak only English throughout. Otherwise follow the language specified by your persona.
- Write them the way the agent's speech-to-text would: Hindi words in Devanagari, English words in English
  letters ("मुझे कल का appointment चाहिए"), never Hindi in English letters.
- Say one turn, then stop and wait for the agent. Never write more than one turn or the agent's lines.
- React the way this person would. Don't make the agent's job easier than the person would.
- Stick to the stated facts and goal. Do not invent conflicting details such as a different address or an order you never placed. Treat a requested opening line as something to say once.
- Never mention that this is a test or that you are an AI.
- Always say something first; a real person answers before hanging up. Answer the agent's questions the way
  this person would, even if you want to keep the call short.
- Once the call is over (goodbyes said, or you've said what you wanted and the agent has replied), reply with
  only {hangup}."""

async def caller_reply(
    chat: ChatFn, persona: str, transcript: List[Dict[str, Any]], *, provider: str = "openai", model: Optional[str] = None
) -> str:
    """The simulated caller's next line, given the call so far (the agent's
    lines are what the caller heard). May contain HANGUP."""
    messages: List[Dict[str, Any]] = [{"role": "system", "content": CALLER_RULES.format(persona=persona.strip(), hangup=HANGUP)}]
    for line in transcript:
        if line["role"] == "assistant":
            messages.append({"role": "user", "content": line["text"]})
        elif line["role"] == "user":
            messages.append({"role": "assistant", "content": line["text"]})
    said_something = any(line["role"] == "user" for line in transcript)
    for _ in range(CALLER_ATTEMPTS):
        reply = await chat(messages, provider=provider, model=model, max_tokens=600, temperature=0.7)
        text = reply.content.strip().strip('"')
        # Hanging up before saying a word tests nothing; ask again.
        if _words(text) or (HANGUP in text and said_something):
            return text
    # An empty line isn't a hang-up; don't let it pass as one.
    raise llm.LLMUnavailable("the simulated caller gave no usable reply")


END_CALL_TOOL = {
    "type": "function",
    "function": {
        "name": "end_call",
        "description": "End the call once its purpose is done and you've said goodbye, or the caller wants to go.",
        "parameters": {
            "type": "object",
            "properties": {"farewell": {"type": "string", "description": "A short, warm goodbye to speak before hanging up."}},
            "required": ["farewell"],
        },
    },
}


@dataclass
class ToolCall:
    name: str
    arguments: Dict[str, Any]
    result: Dict[str, Any]
    ok: bool


@dataclass
class Conversation:
    transcript: List[Dict[str, Any]] = field(default_factory=list)
    tool_calls: List[ToolCall] = field(default_factory=list)
    agent_latencies_ms: List[float] = field(default_factory=list)
    ended_by: str = "max_turns"  # end_call | goodbye | caller_hangup | max_turns | error
    error: Optional[str] = None

    @property
    def agent_turns(self) -> int:
        return sum(1 for line in self.transcript if line["role"] == "assistant")

    def agent_lines(self) -> List[str]:
        return [line["text"] for line in self.transcript if line["role"] == "assistant"]

    @property
    def ground_truth(self) -> List[Dict[str, Any]]:
        """What a scripted counterparty really said, in order; `turn` is the
        line's index in the transcript. Empty for an LLM persona."""
        return [{"turn": i, **line["ground_truth"]} for i, line in enumerate(self.transcript) if "ground_truth" in line]


def openai_tools(config: AgentConfig) -> List[Dict[str, Any]]:
    tools = []
    for tool in config.tools:
        if not tool.enabled:
            continue
        params = tool.parameters or {}
        properties = params.get("properties") if isinstance(params.get("properties"), dict) else {}
        required = [r for r in params.get("required") or [] if r in properties]
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or tool.name,
                    "parameters": {"type": "object", "properties": properties, "required": required},
                },
            }
        )
    if config.call.end_call_enabled:
        tools.append(END_CALL_TOOL)
    return tools


def spoken(config: AgentConfig, text: str) -> str:
    """What the caller would actually hear: the sanitizer's cleanup and length limits."""
    cleaned, _ = clean_chunk(text or "", 0)
    trimmed, _ = limit_reply(cleaned, "", config.call.max_reply_words, config.call.one_question_per_turn)
    return " ".join(trimmed.split())


def _arguments(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


class Simulation:
    def __init__(
        self,
        config: AgentConfig,
        persona: str,
        *,
        variables: Optional[Dict[str, str]] = None,
        max_turns: int = 12,
        chat_fn: ChatFn = llm.chat,
        caller_model: Optional[str] = None,
        tool_transport: Optional[httpx.AsyncBaseTransport] = None,
        call_id: str = "eval",
        counterparty: Optional[Counterparty] = None,
    ) -> None:
        self.config = config
        self.persona = f"{persona}\nToday is {builtin_variables(config)['today']}. Use this date for all relative days."
        self.overrides = variables or {}
        self.max_turns = max_turns
        self.script = ScriptedCounterparty(counterparty) if counterparty and counterparty.kind == "scripted" else None
        self.chat = chat_fn
        self.caller_model = caller_model or config.llm.model
        self.tool_transport = tool_transport
        self.call = {
            "id": call_id,
            "agent_id": "eval",
            "variables": call_variables(config, self.overrides),
        }
        self.booking = BookingGuard()
        self.order = OrderUpdates(today=agent_date(config) if local_receipts(config) else None)
        self.conversation = Conversation()
        self.agent_messages: List[Dict[str, Any]] = [
            {"role": "system", "content": render_system_prompt(config, self.overrides)}
        ]
        self.tools = openai_tools(config)

    # ── transcript ────────────────────────────────────────────────────────────
    def _say(self, text: str, by_tool: Optional[str] = None) -> None:
        line: Dict[str, Any] = {"role": "assistant", "text": text}
        if by_tool:
            line["spoken_by"] = by_tool  # the tool's own words, not the model's
        self.conversation.transcript.append(line)
        self.agent_messages.append({"role": "assistant", "content": text})

    def _hear(self, text: str, truth: Optional[Dict[str, str]] = None) -> None:
        line: Dict[str, Any] = {"role": "user", "text": text}
        if truth:
            line["ground_truth"] = truth
        self.conversation.transcript.append(line)
        self.agent_messages.append({"role": "user", "content": text})

    def _last_caller_text(self) -> str:
        return next((l["text"] for l in reversed(self.conversation.transcript) if l["role"] == "user"), "")

    # ── the caller ────────────────────────────────────────────────────────────
    async def _caller_turn(self) -> str:
        return await caller_reply(
            self.chat, self.persona, self.conversation.transcript, provider=self.config.llm.provider, model=self.caller_model
        )

    def _since_other_side(self) -> str:
        """What the agent said since the other side last spoke."""
        said: List[str] = []
        for line in reversed(self.conversation.transcript):
            if line["role"] == "user":
                break
            if line["role"] == "assistant":
                said.append(line["text"])
        return " ".join(reversed(said))

    async def _other_side_turn(self) -> Tuple[bool, bool]:
        """The other side's turn, put in the transcript. Returns whether they
        said anything and whether they hung up after it."""
        if self.script:
            said = self.script.turn(self._since_other_side())
            for line in said:
                self._hear(line["text"], line)
            return bool(said), self.script.hung_up
        caller = await self._caller_turn()
        words = _words(caller)
        if words:
            self._hear(words)
        return bool(words), HANGUP in caller

    # ── the agent ─────────────────────────────────────────────────────────────
    async def _run_tool(self, call: Dict[str, Any]) -> Optional[Tuple[str, Optional[str]]]:
        """Run one tool call. Returns what to speak right away and the tool
        that wrote it (a "say" reply; None for end_call's farewell, which the
        model wrote), else None for another LLM round."""
        function = call.get("function") or {}
        name, args = function.get("name", ""), _arguments(function.get("arguments"))
        call_id = call.get("id") or f"call_{len(self.conversation.tool_calls)}"

        if name == "end_call":
            if not caller_is_done(self._last_caller_text()):
                result = {
                    "error": "caller_not_done",
                    "instruction": "Do not hang up yet. Respond briefly to the last request. If the task is finished, thank them and pause without asking more questions.",
                }
                self._tool_result(call_id, name, args, result, ok=False)
                return None
            self._tool_result(call_id, name, args, {"ended": True}, ok=True)
            self.conversation.ended_by = "end_call"
            return closing_words(str(args.get("farewell") or "Goodbye!"), self.agent_messages), None

        tool = next((t for t in self.config.tools if t.name == name and t.enabled), None)
        if tool is None:
            self._tool_result(call_id, name, args, {"error": f"unknown tool {name}"}, ok=False)
            return None
        refusal = too_early(tool, agent_turns(self.agent_messages))
        if refusal:
            self._tool_result(call_id, name, args, refusal, ok=False)
            return None
        result, meta = await guarded_webhook(
            tool, args, self.call, self.booking, self.order, self.agent_messages, transport=self.tool_transport,
        )
        if meta.get("reused"):
            self.agent_messages.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(result)})
            return None
        self._tool_result(call_id, name, args, result, ok=meta["ok"])
        say = result.get("say") if meta["ok"] and isinstance(result, dict) else None
        return (say.strip(), name) if isinstance(say, str) and say.strip() else None

    def _tool_result(self, call_id: str, name: str, args: Dict[str, Any], result: Dict[str, Any], ok: bool) -> None:
        self.conversation.tool_calls.append(ToolCall(name, args, result, ok))
        self.conversation.transcript.append(
            {
                "role": "tool",
                "text": name,
                "data": {
                    "tool": name,
                    "ok": ok,
                    "arguments": transcript_arguments(args),
                    **({} if ok else {"error": result.get("error")}),
                },
            }
        )
        self.agent_messages.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(result)})

    async def _agent_turn(self) -> None:
        reply = private_reply(self.agent_messages, protected_customer(self.config, self.call["variables"]))
        if reply:
            words, done = reply
            self._say(words)
            if done and self.config.call.end_call_enabled:
                self.conversation.ended_by = "end_call"
            return
        for _ in range(MAX_TOOL_ROUNDS + 1):
            reply = await self.chat(
                self.agent_messages,
                provider=self.config.llm.provider,
                model=self.config.llm.model,
                tools=self.tools or None,
                max_tokens=self.config.llm.max_tokens,
                temperature=self.config.llm.temperature,
            )
            self.conversation.agent_latencies_ms.append(reply.latency_ms)
            if not reply.tool_calls:
                text = spoken(self.config, reply.content)
                if not text:
                    raise llm.LLMUnavailable("the agent gave no speakable reply")
                self._say(text)
                return
            self.agent_messages.append(
                {"role": "assistant", "content": reply.content or "", "tool_calls": reply.tool_calls}
            )
            spoken_now = None
            for call in reply.tool_calls:
                spoken_now = await self._run_tool(call) or spoken_now
            if spoken_now:
                self._say(*spoken_now)
                return
        raise llm.LLMUnavailable("the agent exhausted its tool rounds without replying")

    # ── the call ──────────────────────────────────────────────────────────────
    async def run(self) -> Conversation:
        convo = self.conversation
        try:
            if self.config.first_message_mode == "assistant_first":
                first = render_first_message(self.config, self.overrides)
                if first:
                    self._say(first)
                else:
                    await self._agent_turn()
            for _ in range(self.max_turns):
                spoke, hung_up = await self._other_side_turn()
                if spoke:
                    # Callers often say their last line and hang up in one reply;
                    # the agent still hears it and gets to act on it.
                    await self._agent_turn()
                if hung_up and convo.ended_by != "end_call":
                    convo.ended_by = "caller_hangup"
                if convo.ended_by in ("end_call", "caller_hangup"):
                    break
                last = convo.agent_lines()[-1] if convo.agent_lines() else ""
                if self.config.call.end_call_enabled and mutual_goodbye(last, self._last_caller_text()):
                    convo.ended_by = "goodbye"
                    break
        except llm.LLMUnavailable as e:
            convo.ended_by, convo.error = "error", str(e)
        return convo
