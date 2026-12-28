"""
What the agent says while a tool runs, so the caller never sits in silence.

- A tool with its own `speak_on_start` line: the agent says it as the call
  starts.
- Otherwise, when the model calls a tool without saying anything first: the
  agent says its `tool_filler` ("जी, एक second।") at once.
- The caller is still waiting after `tool_wait_secs`: the agent says
  `tool_wait_message` ("बस थोड़ा सा और…").

end_call, and a tool about to refuse as too early, get nothing. The filler and
the wait message are said at most once per wait: a chain of silent tool calls
doesn't repeat them, and the next reply with words starts over. None of these
lines joins the LLM context; all go on the call transcript marked as fillers.

Sits right before TTS, after the sanitizer: it sees exactly the reply text the
caller will hear, and each FunctionCallInProgressFrame queued behind it. The
opening line goes out on ToolStartingFrame, as soon as the model names the
tool, rather than once its arguments have streamed in.
"""
from __future__ import annotations

import asyncio
import re
from typing import Optional, Set

from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    FunctionCallCancelFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSSpeakFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from app.agent.order_replies import CANCELLED, CONFIRMED, ROUTINE_LINES, local_receipts, receipt
from app.agent.tool_start import ToolStartingFrame
from app.agent.tools import agent_turns, too_early
from app.agents.schema import AgentConfig
from app.core.call_record import CallRecord

_WORD = re.compile(r"[^\W_]")


def opening_line(config: AgentConfig, tool_name: str, *, quiet: bool, turns: int) -> Optional[str]:
    """What to say as `tool_name` starts: the tool's own line, else the filler
    if the caller has heard nothing yet (`quiet`), else None."""
    tool = next((t for t in config.tools if t.name == tool_name), None)
    if tool is None or too_early(tool, turns):
        return None
    own = tool.speak_on_start.strip()
    filler = config.call.tool_filler.strip()
    return own or (filler if quiet else "") or None


def fixed_lines(config: AgentConfig) -> list[str]:
    """Generic tool speech. A receipt still needs a matching successful write."""
    lines = [config.call.acknowledgment, config.call.tool_filler, config.call.tool_wait_message]
    if local_receipts(config):
        lines += [CONFIRMED, CANCELLED, *ROUTINE_LINES]
    lines += [t.speak_on_start for t in config.tools if t.enabled]
    return list(dict.fromkeys(line.strip() for line in lines if line.strip()))


class ToolFiller(FrameProcessor):
    """Between the sanitizer and TTS: fill the silence while tools run."""

    def __init__(self, config: AgentConfig, record: CallRecord, context: Optional[LLMContext] = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._config, self._record, self._context = config, record, context
        self._direct_receipt = local_receipts(config)
        self._said_something = False  # this reply has words the caller hears
        self._filled = False  # the caller was asked to hold during this wait
        self._waited = False  # the wait message was said during this wait
        self._running: Set[str] = set()
        self._opened: Set[str] = set()  # tool calls whose opening line was decided
        self._timer: Optional[asyncio.Task] = None

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if direction != FrameDirection.DOWNSTREAM:
            return
        if isinstance(frame, LLMFullResponseStartFrame):
            self._said_something = False
        elif isinstance(frame, LLMTextFrame) and _WORD.search(frame.text):
            self._said_something = True
            self._filled = self._waited = False
        elif isinstance(frame, ToolStartingFrame) and frame.function_name != "end_call":
            # Local receipts need the arguments before deciding whether to speak.
            if not (self._direct_receipt and frame.function_name == "update_order"):
                await self._open(frame.tool_call_id, frame.function_name)
        elif isinstance(frame, FunctionCallInProgressFrame) and frame.function_name != "end_call":
            await self._tool_started(frame)
        elif isinstance(frame, (FunctionCallResultFrame, FunctionCallCancelFrame)):
            self._running.discard(frame.tool_call_id)
            if not self._running:
                await self._stop_timer()
        elif isinstance(frame, (EndFrame, CancelFrame)):
            await self._stop_timer()

    async def cleanup(self) -> None:
        await self._stop_timer()
        await super().cleanup()

    async def _open(self, tool_call_id: str, function_name: str, arguments: dict | None = None) -> None:
        """Say the tool's opening line, once per call."""
        if tool_call_id in self._opened:
            return
        self._opened.add(tool_call_id)
        turns = agent_turns(self._context.get_messages()) if self._context is not None else 0
        quiet = not (self._said_something or self._filled)
        line = opening_line(self._config, function_name, quiet=quiet, turns=turns)
        if (self._direct_receipt and function_name == "update_order" and self._context is not None
                and arguments and receipt(self._context.get_messages(), arguments.get("action"), arguments.get("delivery_date"))):
            return  # The local order handler speaks its verified result immediately.
        if line:
            self._filled = True
            await self._say(line)

    async def _tool_started(self, frame: FunctionCallInProgressFrame) -> None:
        self._running.add(frame.tool_call_id)
        await self._open(frame.tool_call_id, frame.function_name, frame.arguments)
        message = self._config.call.tool_wait_message.strip()
        if message and not self._waited and self._timer is None:
            self._timer = self.create_task(self._wait_then_say(message))

    async def _wait_then_say(self, message: str) -> None:
        await asyncio.sleep(self._config.call.tool_wait_secs)
        self._timer = None
        if self._running and not self._waited:
            self._waited = True
            await self._say(message)

    async def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            await self.cancel_task(timer)

    async def _say(self, text: str) -> None:
        self._record.add_line("assistant", text, data={"filler": True})
        await self.push_frame(TTSSpeakFrame(text, append_to_context=False))
