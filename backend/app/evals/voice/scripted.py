"""
Voice test calls with a caller who follows a script, to hunt for one failure
at a time: says "Hello?" over the greeting, answers in single words, pauses
mid-address, cuts into the agent, stays silent. After the script runs out the
scenario's simulated caller carries on, so the call still ends naturally.

Every call also gets the health checks (app/evals/voice/health.py), so a
silent greeting, a missed line or a dropped "नहीं" fails it even when the
scenario's own checks pass.

    uv run python -m app.evals evals/stress/cod.yaml --voice
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Dict, List, Optional

import numpy as np

from app import llm
from app.agents.prompting import agent_date, builtin_variables
from app.agents.repo import AgentRecord
from app.core.store import CallRepo
from app.evals.checks import evaluate
from app.evals.runner import RunResult, SuiteReport, pick, run_many
from app.evals.scenarios import Interrupt, Scenario, Suite, require_voice_support
from app.evals.simulator import HANGUP, ChatFn, caller_reply
from app.evals.voice.call import (
    POLL_SECS,
    QUIET_SECS,
    REPLY_TIMEOUT_SECS,
    SpeakFn,
    VoiceCall,
)
from app.evals.voice.health import PAUSE, Spoken, health_checks, plain
from app.evals.voice.speech import RATE, synthesize
from app.evals.voice.suite import CONCURRENCY
from app.evals.voice.transport import LineTiming

PAUSE_SECS = 0.9  # a " | " in a caller line
PICK_UP_SECS = 0.3  # an `opens_with` line starts this soon after the call connects
AUDIBLE_SECS = 0.15  # the agent's audio played this recently: it's talking
SILENCE_FLOOR = 300  # 16-bit amplitude below which a clip's edges count as silence


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _trim(pcm: bytes) -> bytes:
    """A clip without the silence a TTS pads it with, so pauses are exact."""
    samples = np.frombuffer(pcm, dtype="<i2")
    loud = np.flatnonzero(np.abs(samples) > SILENCE_FLOOR)
    return samples[loud[0] : loud[-1] + 1].tobytes() if len(loud) else pcm


class ScriptedCall(VoiceCall):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.timing = LineTiming()
        self.transport.input().timing = self.transport.output().timing = self.timing
        self.spoken: List[Spoken] = []
        self.script = list(self.scenario.lines)
        self.connected_at: Optional[float] = None
        self.first_audio_at: Optional[float] = None
        self.caller_done_at = 0.0  # when the caller last finished a line (monotonic)
        # Scripted lines are synthesized up front, so they're said the moment
        # the agent stops, as a person would; a slow caller trips idle check-ins.
        self._clips: Dict[str, asyncio.Task] = {}

    def _prepare(self, lines: List[str]) -> None:
        for line in lines:
            if line.strip() and line not in self._clips:
                self._clips[line] = asyncio.create_task(self._synthesize(line))

    async def _speech(self, line: str) -> bytes:
        clip = self._clips.get(line)
        return await clip if clip is not None else await self._synthesize(line)

    async def _synthesize(self, line: str) -> bytes:
        parts = [p.strip() for p in line.split(PAUSE) if p.strip()]
        if len(parts) == 1:
            pcm = await self.speak(parts[0], self.voice)
            # Some voices append a second of zeros or faint quantization
            # noise. Only trim the tail below both -66 dBFS and -60 dB
            # relative to the clip peak. Retain 100 ms after the last sound.
            samples = np.frombuffer(pcm, dtype="<i2")
            levels = np.abs(samples.astype(np.int32))
            floor = min(16, int(levels.max(initial=0)) // 1000)
            sound = np.flatnonzero(levels > floor)
            return samples[:sound[-1] + 1 + RATE // 10].tobytes() if len(sound) else pcm
        gap = bytes(int(RATE * PAUSE_SECS) * 2)
        clips = [_trim(await self.speak(p, self.voice)) for p in parts]
        return gap.join(clips)

    async def _say(
        self, text: str, bot: asyncio.Task, *, expect_heard: bool = True, remember: bool = True, cuts_in: bool = False
    ) -> None:
        """Say a line and listen while saying it: when the agent's audio
        started over it, and when it went quiet."""
        if remember:
            self.dialogue.append({"role": "user", "text": plain(text)})
        source, output = self.transport.input(), self.transport.output()
        line = Spoken(plain(text), _now(), _now(), expect_heard, cuts_in)
        pcm = await self._speech(text)
        if bot.done():
            return  # hung up before synthesis finished, nothing played
        line.start, began = _now(), time.monotonic()
        talking = output.quiet_for() < AUDIBLE_SECS
        self.timing.begin(expect_heard)
        source.say(pcm)
        while source.speaking and not bot.done():
            await asyncio.sleep(POLL_SECS)
            now_talking, into = output.quiet_for() < AUDIBLE_SECS, round(time.monotonic() - began, 2)
            if now_talking and not talking and line.agent_started_at is None:
                line.agent_started_at = into
            if talking and not now_talking and line.agent_stopped_at is None:
                line.agent_stopped_at = into
            talking = now_talking
        self.caller_done_at = time.monotonic()
        line.truncated = source.speaking
        line.end = _now()
        self.spoken.append(line)

    async def _watch_greeting(self) -> None:
        output = self.transport.output()
        while not output.last_audio_at:
            await asyncio.sleep(0.01)
        self.first_audio_at = time.monotonic()

    def greeting_secs(self) -> Optional[float]:
        if self.agent.config.first_message_mode != "assistant_first" or self.connected_at is None:
            return None
        return float("inf") if self.first_audio_at is None else self.first_audio_at - self.connected_at

    async def _reply_after(self, bot: asyncio.Task, since: float) -> bool:
        """Like _agent_turn, but only counts the agent's audio after `since`."""
        output = self.transport.output()
        deadline = time.monotonic() + REPLY_TIMEOUT_SECS
        while time.monotonic() < deadline:
            if bot.done():
                return False
            lines = self._new_agent_lines()
            if lines and output.last_audio_at > since and output.quiet_for() >= QUIET_SECS:
                last = lines[-1]
                if not last.get("interrupted") and not (last.get("data") or {}).get("filler"):
                    return True
            await asyncio.sleep(POLL_SECS)
        raise TimeoutError(f"the agent didn't reply within {REPLY_TIMEOUT_SECS:.0f} s")

    async def _cut_in(self, bot: asyncio.Task, plan: Interrupt) -> bool:
        """Wait for the agent to start this turn, talk over it `after_secs` in,
        then wait for its answer to that."""
        output = self.transport.output()
        deadline = time.monotonic() + REPLY_TIMEOUT_SECS
        while output.last_audio_at <= self.caller_done_at:
            if bot.done():
                return False
            if time.monotonic() > deadline:
                raise TimeoutError(f"the agent didn't start talking within {REPLY_TIMEOUT_SECS:.0f} s")
            await asyncio.sleep(POLL_SECS)
        await asyncio.sleep(plan.after_secs)
        if bot.done():
            return False
        await self._say(plan.line, bot, remember=False, cuts_in=True)
        if not await self._reply_after(bot, self.caller_done_at):
            return False
        # The caller heard the agent's cut-off words, then their own, then the answer.
        lines = self._new_agent_lines()
        cut = [line for line in lines if line.get("interrupted")]
        rest = [line for line in lines if not line.get("interrupted")]
        self.dialogue.extend({"role": "assistant", "text": line["text"]} for line in cut)
        self.dialogue.append({"role": "user", "text": plain(plan.line)})
        self.dialogue.extend({"role": "assistant", "text": line["text"]} for line in rest)
        self.agent_lines_heard += len(lines)
        return True

    async def _next_agent_turn(self, bot: asyncio.Task, index: int) -> bool:
        plan = self.scenario.interrupt
        if plan and plan.on_turn == index:
            return await self._cut_in(bot, plan)
        return await self._agent_turn(bot)

    async def _talk(self, bot: asyncio.Task, max_turns: int) -> str:
        await asyncio.wait_for(self.transport.input().ready.wait(), 30)
        plan = self.scenario.interrupt
        self._prepare([self.scenario.opens_with, *self.script, plan.line if plan else ""])
        self.connected_at = time.monotonic()
        watch = asyncio.create_task(self._watch_greeting())
        try:
            await self.transport.connect()
            if self.scenario.opens_with:
                await asyncio.sleep(PICK_UP_SECS)
                await self._say(self.scenario.opens_with, bot, expect_heard=False)
            # The persona needs today's date to turn "Saturday" into the right day.
            persona = f"{self.scenario.caller}\nToday is {builtin_variables(self.agent.config)['today']}."
            agent_first = self.agent.config.first_message_mode == "assistant_first"
            for turn in range(max_turns):
                if (turn or agent_first) and not await self._next_agent_turn(bot, turn):
                    return self._agent_ending()
                if self.script:
                    line = self.script.pop(0)
                else:
                    line = await caller_reply(self.chat, persona, self.dialogue, model=self.caller_model)
                words = line.replace(HANGUP, "").strip()
                if words:
                    await self._say(words, bot)
                if HANGUP in line or turn == max_turns - 1:
                    if words:  # the last line may be the decision that triggers a tool
                        await self._agent_turn(bot)
                    if self.state.record.has_stage("ended_by_agent"):
                        return "end_call"
                    if HANGUP in line:
                        return "caller_hangup"
            return "max_turns"
        finally:
            watch.cancel()
            for clip in self._clips.values():
                clip.cancel()
            await asyncio.gather(watch, *self._clips.values(), return_exceptions=True)

    def _agent_ending(self) -> str:
        return "end_call" if self.state.record.has_stage("ended_by_agent") else "agent_hangup"


async def run_scripted_scenario(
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
    call = ScriptedCall(agent, scenario, chat_fn=chat_fn, speak=speak, caller_model=caller_model)
    convo = await call.run(max_turns)
    saved = await CallRepo.get(call.call_id)
    analysis = saved.analysis if saved else None
    metrics = (saved.metrics if saved else None) or {}
    latencies = list(metrics.get("user_to_bot_ms") or [])
    checks = evaluate(scenario.expect, convo, analysis, today=today)
    if not convo.error:
        checks += health_checks(
            call.spoken,
            call.state.record.transcript,
            call.state.record.stages,
            latencies,
            call.greeting_secs(),
        )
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
        agent_latencies_ms=latencies,
        line_gaps_ms=call.timing.gaps_ms,
        seconds=round(time.perf_counter() - started, 1),
        error=convo.error,
        call_id=call.call_id,
    )


async def run_scripted_suite(
    agent: AgentRecord,
    suite: Suite,
    *,
    runs: int,
    only: Optional[List[str]] = None,
    caller_model: Optional[str] = None,
    on_result=None,
) -> SuiteReport:
    require_voice_support(pick(suite, only))
    config = agent.config
    report = SuiteReport(suite=suite.suite, agent=f"agent:{agent.id} v{agent.version}", model=f"{config.llm.provider}:{config.llm.model}")

    async def play(scenario: Scenario, run: int) -> RunResult:
        return await run_scripted_scenario(agent, scenario, run, max_turns=suite.max_turns, caller_model=caller_model)

    report.runs = await run_many(pick(suite, only), runs, play, concurrency=CONCURRENCY, on_result=on_result)
    return report
