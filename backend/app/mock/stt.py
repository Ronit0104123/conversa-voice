"""
Mock STT service for Conversa Ai.

Each time the caller stops talking (VAD stop, broadcast upstream by the user
aggregator), emits the next line of a scripted patient call as interim +
final transcripts — the same frames DeepgramSTTService produces.

Audio frames pass straight through so VAD and turn detection downstream keep
working on the real microphone signal.

Mock results are only evidence the plumbing works; they say nothing about a
real provider's accuracy or latency.
"""
from __future__ import annotations

import asyncio
import itertools
import time
from typing import List, Optional

import structlog
from pipecat.frames.frames import (
    Frame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

logger = structlog.get_logger(__name__)

_DEFAULT_PHRASES = [
    "Hi, I'd like to book an appointment please.",
    "It's Jordan Lee, date of birth March third, 1988.",
    "Just my annual physical. Something next week in the morning would be great.",
    "Yes, the first one works.",
    "No, that's everything. Thank you!",
]


def _ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class MockSTTService(FrameProcessor):
    def __init__(
        self,
        phrases: Optional[List[str]] = None,
        fake_delay_ms: int = 250,
        interim_count: int = 3,
        scripted: bool = True,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        # scripted=False: never invent caller speech (used when the LLM is real,
        # so typed messages are the only caller input).
        self._scripted = scripted
        self._phrases = itertools.cycle(phrases or _DEFAULT_PHRASES)
        self._delay_s = fake_delay_ms / 1000.0
        self._interim_count = max(1, interim_count)
        self._task: Optional[asyncio.Task] = None

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, VADUserStartedSpeakingFrame):
            # Still talking (a mid-sentence pause) — don't finalize yet.
            if self._task and not self._task.done():
                await self.cancel_task(self._task)
            self._task = None
        elif isinstance(frame, VADUserStoppedSpeakingFrame) and self._task is None and self._scripted:
            self._task = self.create_task(self._emit())
        await self.push_frame(frame, direction)

    async def _emit(self) -> None:
        # Wait out short pauses so one utterance maps to one scripted line.
        await asyncio.sleep(max(self._delay_s, 0.7))
        text = next(self._phrases)
        words = text.split()
        for i in range(1, self._interim_count + 1):
            partial = " ".join(words[: max(1, len(words) * i // self._interim_count)])
            await self.push_frame(InterimTranscriptionFrame(text=partial, user_id="caller", timestamp=_ts()))
            await asyncio.sleep(0.05)
        await self.push_frame(TranscriptionFrame(text=text, user_id="caller", timestamp=_ts(), finalized=True))
        logger.debug("mock_stt.final", text=text)
        self._task = None
