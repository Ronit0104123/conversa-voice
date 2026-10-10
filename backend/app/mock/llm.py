"""
Mock LLM service for Conversa.

Used when an agent's LLM provider has no API key (PROVIDER_MODE=auto). It
answers the latest caller message with a short canned reply that says it is a
mock, streamed token by token (LLMFullResponseStart → LLMTextFrame… →
LLMFullResponseEnd), the same frames a real LLM service produces, so the
LLM→TTS path, transcript and latency metrics all work without any keys.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Optional

import structlog
from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    MetricsFrame,
)
from pipecat.metrics.metrics import TTFBMetricsData
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

logger = structlog.get_logger(__name__)


def _text_of(message: dict) -> str:
    content: Any = message.get("content", "")
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content or "")


class MockLLMService(FrameProcessor):
    def __init__(self, fake_ttfb_ms: int = 350, tokens_per_second: int = 45, **kwargs) -> None:
        super().__init__(**kwargs)
        self._ttfb_s = fake_ttfb_ms / 1000.0
        self._token_delay = 1.0 / max(1, tokens_per_second)
        self._task: Optional[asyncio.Task] = None

    async def _cancel_stream(self) -> None:
        if self._task and not self._task.done():
            await self.cancel_task(self._task)
        self._task = None

    def _reply(self, user_text: Optional[str]) -> str:
        """A short canned answer; says plainly that it is a mock."""
        t = (user_text or "").lower()
        if not user_text:
            return "Hi! I'm running as a mock language model, so my replies are canned. How can I help?"
        if re.search(r"\b(bye|goodbye|that'?s (all|everything)|no,? thanks?|thank(s| you))\b", t):
            return "You're welcome. Thanks for trying the mock agent. Goodbye!"
        if re.search(r"\b(what can you do|help me with|who are you|what are you)\b", t):
            return (
                "I'm a mock voice agent. Add an API key for the agent's language model "
                "and I'll answer with the real prompt and tools. Anything else?"
            )
        return (
            "This is a mock reply: no language model key is set for this agent, "
            "so I can't really answer yet. Add the key and call again. Anything else?"
        )

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            messages = frame.context.get_messages()
            user_text = next((_text_of(m) for m in reversed(messages) if m.get("role") == "user"), None)
            await self._cancel_stream()
            self._task = self.create_task(self._stream(self._reply(user_text)))
        elif isinstance(frame, InterruptionFrame):
            # Caller barged in: stop generating, like a real LLM service does.
            await self._cancel_stream()
            await self.push_frame(frame, direction)
        else:
            await self.push_frame(frame, direction)

    async def _stream(self, reply: str) -> None:
        start = time.monotonic()
        await self.push_frame(LLMFullResponseStartFrame())
        await asyncio.sleep(self._ttfb_s)
        await self.push_frame(
            MetricsFrame(data=[TTFBMetricsData(processor=self.name, model="mock", value=time.monotonic() - start)])
        )
        for i, word in enumerate(reply.split(" ")):
            await self.push_frame(LLMTextFrame(text=word if i == 0 else f" {word}"))
            await asyncio.sleep(self._token_delay)
        await self.push_frame(LLMFullResponseEndFrame())
        logger.debug("mock_llm.reply", reply=reply)
