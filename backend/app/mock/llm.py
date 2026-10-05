"""
Mock LLM service for Conversa Ai.

A tiny rule-based receptionist. It reacts to the latest caller message in the
LLMContextFrame the user aggregator sends, and streams its reply token by
token (LLMFullResponseStart → LLMTextFrame… → LLMFullResponseEnd), the same
frames a real LLM service produces — so the LLM→TTS streaming path, the
transcript and the UI action cards all work without any API keys.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Awaitable, Callable, Optional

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
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame

from app.config import get_clinic_config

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
        # Set by the bot so scripted action cards are logged like real tool calls.
        self.on_action: Optional[Callable[[dict], Awaitable[None]]] = None

    async def _cancel_stream(self) -> None:
        if self._task and not self._task.done():
            await self.cancel_task(self._task)
        self._task = None

    def _reply(self, user_text: Optional[str]) -> tuple[str, Optional[dict]]:
        clinic = get_clinic_config()
        t = (user_text or "").lower()
        if not user_text:
            return (
                f"Thanks for calling {clinic.name}, this is {clinic.agent_name}. How can I help you today?",
                None,
            )
        if re.search(r"\b(emergency|chest pain|can't breathe|cannot breathe|bleeding)\b", t):
            return (
                "If this is a medical emergency, please hang up and call nine one one right away. "
                "I can also connect you to our nurse line now.",
                {"kind": "transfer", "title": "Emergency guidance given", "detail": "Directed to 911"},
            )
        if "refill" in t or "prescription" in t:
            return ("I can send a refill request to your provider. First, may I have your full name and date of birth?", None)
        if "cancel" in t:
            return ("I can help cancel that. May I have your full name and date of birth?", None)
        if "hour" in t or "open" in t:
            return (f"We're open weekdays from eight A M, and Saturday mornings for urgent visits. Anything else?", None)
        if re.search(r"\b(birth|born|19\d\d|20\d\d)\b", t):
            return (
                "Thank you, Jordan, I've found your chart. What kind of visit is this, and when works best for you?",
                {"kind": "verify", "title": "Identity verified", "detail": "Jordan L."},
            )
        if re.search(r"\b(physical|check ?up|morning|afternoon|next week|tomorrow)\b", t):
            return (
                "Let me check. I have Tuesday at nine forty A M with Doctor Patel, "
                "or Wednesday at eight twenty A M with Doctor Okafor. Would either of those work?",
                {"kind": "search", "title": "Found 2 openings", "detail": "Tue 9:40 AM · Wed 8:20 AM"},
            )
        if re.search(r"\b(yes|works|first|second|perfect|sounds good)\b", t):
            return (
                "You're all set for Tuesday at nine forty A M with Doctor Patel. "
                "You'll get a text with your intake forms. Is there anything else I can help with?",
                {"kind": "booked", "title": "Appointment booked", "detail": "Tue 9:40 AM · Dr. Anika Patel"},
            )
        if re.search(r"\b(book|appointment|schedule|see the doctor|visit)\b", t):
            return ("I'd be happy to help with that. Can I get your full name and date of birth?", None)
        if re.search(r"\b(no|that's all|that's everything|thank)\b", t):
            return ("You're very welcome. Take care, and we'll see you soon. Goodbye!", None)
        return (
            "I'm running in demo mode without live AI keys, so my answers are scripted. "
            "Add your API keys to talk with the real assistant.",
            None,
        )

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            messages = frame.context.get_messages()
            user_text = next((_text_of(m) for m in reversed(messages) if m.get("role") == "user"), None)
            await self._cancel_stream()
            self._task = self.create_task(self._stream(*self._reply(user_text)))
        elif isinstance(frame, InterruptionFrame):
            # Caller barged in: stop generating, like a real LLM service does.
            await self._cancel_stream()
            await self.push_frame(frame, direction)
        else:
            await self.push_frame(frame, direction)

    async def _stream(self, reply: str, card: Optional[dict]) -> None:
        start = time.monotonic()
        await self.push_frame(LLMFullResponseStartFrame())
        await asyncio.sleep(self._ttfb_s)
        await self.push_frame(
            MetricsFrame(data=[TTFBMetricsData(processor=self.name, model="mock", value=time.monotonic() - start)])
        )
        if card:
            await self.push_frame(RTVIServerMessageFrame(data={"type": "action", **card}))
            if self.on_action:
                await self.on_action(card)
        for i, word in enumerate(reply.split(" ")):
            await self.push_frame(LLMTextFrame(text=word if i == 0 else f" {word}"))
            await asyncio.sleep(self._token_delay)
        await self.push_frame(LLMFullResponseEndFrame())
        logger.debug("mock_llm.reply", reply=reply)
