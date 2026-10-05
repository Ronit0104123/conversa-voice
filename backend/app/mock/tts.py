"""
Mock TTS service for Conversa Ai.

Subclasses Pipecat's TTSService, so sentence aggregation, TTSStarted/Stopped,
word-level TTSTextFrames (which feed the transcript and LLM context),
interruptions and metrics all behave exactly as with a real provider.

Instead of speech it renders a soft, syllable-paced murmur so you can *hear*
turn-taking and barge-in working without any API keys.
"""
from __future__ import annotations

import asyncio
import math
import struct
from typing import AsyncGenerator

from pipecat.frames.frames import Frame, TTSAudioRawFrame
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import TTSService


def _murmur(duration_s: float, sample_rate: int, phase: float) -> bytes:
    """A gentle 180–240 Hz hum with a ~4 Hz syllable envelope."""
    n = int(duration_s * sample_rate)
    samples = []
    for i in range(n):
        t = phase + i / sample_rate
        envelope = 0.5 - 0.5 * math.cos(2 * math.pi * 4.0 * t)
        freq = 210 + 30 * math.sin(2 * math.pi * 0.7 * t)
        samples.append(int(1400 * envelope * math.sin(2 * math.pi * freq * t)))
    return struct.pack(f"<{n}h", *samples)


class MockTTSService(TTSService):
    Settings = TTSSettings

    def __init__(
        self,
        fake_ttfb_ms: int = 90,
        chunk_duration_ms: int = 20,
        sample_rate: int = 24000,
        channels: int = 1,
        **kwargs,
    ) -> None:
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=sample_rate,
            settings=TTSSettings(model="mock", voice="mock", language="en"),
            **kwargs,
        )
        self._fake_ttfb_s = fake_ttfb_ms / 1000.0
        self._chunk_s = chunk_duration_ms / 1000.0
        self._channels = channels

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        await self.start_tts_usage_metrics(text)
        await asyncio.sleep(self._fake_ttfb_s)
        await self.stop_ttfb_metrics()

        # ~15 characters per second ≈ natural speaking rate.
        duration = max(0.4, len(text) / 15.0)
        chunks = int(duration / self._chunk_s)
        for i in range(chunks):
            yield TTSAudioRawFrame(
                audio=_murmur(self._chunk_s, self.sample_rate, i * self._chunk_s),
                sample_rate=self.sample_rate,
                num_channels=self._channels,
                context_id=context_id,
            )
