"""
One voice test call: a scenario's simulated caller talks to the agent's real
pipeline (app/bot.py run_bot) through SimTransport.

The caller hears the agent's words as text (what the agent said, not what
a recognizer made of it) and is heard by the agent as audio: their lines are
synthesized and streamed in real time, so the agent's speech-to-text, VAD
and Smart Turn do their real jobs. The call is saved like any other, under
the "test" channel, with its turn log, flags and post-call analysis, and the
scenario's checks run on it.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import asdict
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, List, Optional

import structlog
from pipecat.transports.base_transport import TransportParams

from app import llm
from app.agent.state import CallState
from app.agents.prompting import agent_date, builtin_variables
from app.agents.repo import AgentRecord
from app.core.store import TEST_CHANNEL, CallRepo
from app.evals.checks import evaluate
from app.evals.runner import RunResult
from app.evals.scenarios import Scenario
from app.evals.simulator import HANGUP, ChatFn, Conversation, ToolCall, caller_reply
from app.evals.voice.speech import pick_voice, synthesize
from app.evals.voice.transport import SimTransport

log = structlog.get_logger()

SpeakFn = Callable[[str, str], Awaitable[bytes]]

QUIET_SECS = 0.8  # the agent's audio silent this long, after its line: its turn is over
REPLY_TIMEOUT_SECS = 45.0
CALL_TIMEOUT_SECS = 600.0
WRAP_UP_SECS = 90.0  # for the call to close: final save, flags, post-call analysis
POLL_SECS = 0.05


def conversation(record_transcript: List[Dict[str, Any]], ended_by: str, error: Optional[str]) -> Conversation:
    """The saved call as the checks see it: lines, tool calls, how it ended.
    Fillers said while a tool ran are left out: they're fixed lines, not the
    agent's replies, and text runs have none."""
    convo = Conversation(ended_by=ended_by, error=error)
    for line in record_transcript:
        data = line.get("data") or {}
        if data.get("filler"):
            continue
        if line["role"] in ("assistant", "user"):
            convo.transcript.append({"role": line["role"], "text": line["text"]})
        elif line["role"] == "tool" and data.get("kind") == "end":
            convo.tool_calls.append(ToolCall("end_call", {}, {}, True))
        elif line["role"] == "tool" and data.get("tool"):
            convo.tool_calls.append(ToolCall(data["tool"], data.get("arguments") or {}, {}, bool(data.get("ok"))))
            convo.transcript.append({"role": "tool", "text": data["tool"], "data": data})
    return convo


class VoiceCall:
    def __init__(self, agent: AgentRecord, scenario: Scenario, *, chat_fn: ChatFn, speak: SpeakFn, caller_model: Optional[str]) -> None:
        self.agent, self.scenario = agent, scenario
        self.chat, self.speak, self.caller_model = chat_fn, speak, caller_model
        self.state = CallState(
            session_id=f"test-{uuid.uuid4().hex[:16]}", channel=TEST_CHANNEL, agent_id=agent.id, agent_version=agent.version
        )
        self.transport = SimTransport(TransportParams(audio_in_enabled=True, audio_out_enabled=True))
        self.voice = pick_voice(scenario.id, agent.config.tts.voice)
        # What the caller knows: their own words, and the agent's.
        self.dialogue: List[Dict[str, str]] = []
        self.agent_lines_heard = 0
        self.caller_done_at = 0.0

    @property
    def call_id(self) -> str:
        return self.state.record.call_id

    def _new_agent_lines(self) -> List[Dict[str, Any]]:
        said = [line for line in self.state.record.transcript if line["role"] == "assistant"]
        return said[self.agent_lines_heard :]

    def _agent_done(self) -> bool:
        """The agent said something new, and not just "one second" while a
        tool runs (a caller waits through that), and has gone quiet."""
        lines = self._new_agent_lines()
        holding = bool(lines) and (lines[-1].get("data") or {}).get("filler")
        output = self.transport.output()
        return (
            bool(lines)
            and not holding
            and not lines[-1].get("interrupted")
            and output.last_audio_at > self.caller_done_at
            and output.quiet_for() >= QUIET_SECS
        )

    async def _agent_turn(self, bot: asyncio.Task) -> bool:
        """Wait until the agent has said something new and gone quiet; False
        if the call ended instead."""
        deadline = time.monotonic() + REPLY_TIMEOUT_SECS
        while time.monotonic() < deadline:
            if bot.done():
                return False
            if self._agent_done() and not self.state.ending:
                lines = self._new_agent_lines()
                self.dialogue.extend({"role": "assistant", "text": line["text"]} for line in lines)
                self.agent_lines_heard += len(lines)
                return True
            await asyncio.sleep(POLL_SECS)
        raise TimeoutError(f"the agent didn't reply within {REPLY_TIMEOUT_SECS:.0f} s")

    async def _say(self, text: str, bot: asyncio.Task) -> None:
        self.dialogue.append({"role": "user", "text": text})
        source = self.transport.input()
        source.say(await self.speak(text, self.voice))
        while source.speaking and not bot.done():  # the agent may hang up mid-sentence
            await asyncio.sleep(POLL_SECS)
        # Ignore fragments that played during the caller's line. Treating
        # them as the reply makes the next caller line interrupt the real one.
        self.caller_done_at = time.monotonic()

    async def _talk(self, bot: asyncio.Task, max_turns: int) -> str:
        """Play the caller until someone hangs up; how the call ended."""
        await asyncio.wait_for(self.transport.input().ready.wait(), 30)
        await self.transport.connect()
        persona = f"{self.scenario.caller}\nToday is {builtin_variables(self.agent.config)['today']}. Use this date for all relative days."
        agent_first = self.agent.config.first_message_mode == "assistant_first"
        for turn in range(max_turns):
            if (turn or agent_first) and not await self._agent_turn(bot):
                return "end_call" if self.state.record.has_stage("ended_by_agent") else "agent_hangup"
            line = await caller_reply(self.chat, persona, self.dialogue, model=self.caller_model)
            words = line.replace(HANGUP, "").strip()
            if words:
                await self._say(words, bot)
            if HANGUP in line or turn == max_turns - 1:
                # The last utterance may contain the decision that triggers
                # a tool. Give the pipeline the same reply window as usual.
                if words:
                    await self._agent_turn(bot)
                if self.state.record.has_stage("ended_by_agent"):
                    return "end_call"
                if HANGUP in line:
                    return "caller_hangup"
        return "max_turns"

    async def run(self, max_turns: int) -> Conversation:
        from app.bot import run_bot  # the server's runtime; heavy imports

        args = SimpleNamespace(handle_sigint=False, pipeline_idle_timeout_secs=None)
        bot = asyncio.create_task(run_bot(self.transport, self.state, args, self.agent, dict(self.scenario.variables)))
        ended_by, error = "error", None
        try:
            ended_by = await asyncio.wait_for(self._talk(bot, max_turns), CALL_TIMEOUT_SECS)
        except (TimeoutError, llm.LLMUnavailable) as exc:
            error = str(exc) or type(exc).__name__
        except Exception as exc:
            log.exception("voice_test_failed", call_id=self.call_id)
            error = str(exc) or type(exc).__name__
        finally:
            if not bot.done():
                await self.transport.disconnect()
            try:
                await asyncio.wait_for(bot, WRAP_UP_SECS)
            except Exception as exc:
                log.exception("voice_test_wrap_up_failed", call_id=self.call_id)
                error = error or str(exc) or type(exc).__name__
        if self.state.record.outcome == "error" or self.state.record.has_stage("error"):
            error = error or "the voice pipeline failed"
        if error:
            ended_by = "error"
        return conversation(self.state.record.transcript, ended_by, error)


async def run_voice_scenario(
    agent: AgentRecord,
    scenario: Scenario,
    run: int,
    *,
    max_turns: int,
    chat_fn: ChatFn = llm.chat,
    speak: SpeakFn = synthesize,
    caller_model: Optional[str] = None,
) -> RunResult:
    started = time.perf_counter()
    today = agent_date(agent.config)
    call = VoiceCall(agent, scenario, chat_fn=chat_fn, speak=speak, caller_model=caller_model)
    convo = await call.run(max_turns)
    saved = await CallRepo.get(call.call_id)
    analysis = saved.analysis if saved else None
    checks = evaluate(scenario.expect, convo, analysis, today=today)
    metrics = (saved.metrics if saved else None) or {}
    return RunResult(
        scenario=scenario.id,
        run=run,
        passed=all(c.passed for c in checks),
        checks=[asdict(c) for c in checks],
        ended_by=convo.ended_by,
        agent_turns=convo.agent_turns,
        tool_calls=[{"name": c.name, "arguments": c.arguments, "ok": c.ok} for c in convo.tool_calls],
        analysis=analysis,
        transcript=convo.transcript,
        agent_latencies_ms=list(metrics.get("user_to_bot_ms") or []),
        seconds=round(time.perf_counter() - started, 1),
        error=convo.error,
        call_id=call.call_id,
    )
