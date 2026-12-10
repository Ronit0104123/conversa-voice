"""
Azure TTS that keeps its connection warm between replies.

Pipecat interrupts the TTS every time the caller starts talking, even when
the agent is silent, and Pipecat's Azure service answers every interruption
with stop_speaking(), which drops Azure's connection. The first sentence of
the next reply then waits for a fresh one: 0.65-0.8 s to first audio instead
of 0.1-0.2 s (measured against centralindia), a pause callers hear before
nearly every answer.

Here Azure is stopped only while it is synthesizing (a real barge-in). After
such a stop, and at the start of the call, a short silent request warms a
new connection; its audio and events are dropped, and a reply waits for it
rather than racing it.
"""
from __future__ import annotations

import asyncio
from typing import AsyncGenerator, Optional

from loguru import logger
from pipecat.frames.frames import Frame, InterruptionFrame, StartFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.azure.tts import AzureTTSService

WARM_UP_BREAK_MS = 50


class WarmAzureTTSService(AzureTTSService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._synthesizing = False
        self._muted = False  # a warm-up is running: its events aren't for the call
        self._warming: Optional[asyncio.Task] = None

    # ── Warming ───────────────────────────────────────────────────────────────
    async def start(self, frame: StartFrame):
        await super().start(frame)
        self._warm_up()

    def _warm_up(self) -> None:
        if self._speech_synthesizer is not None and self._warming is None:
            self._warming = self.create_task(self._warm(), name="azure_tts_warm_up")

    def _warm_up_ssml(self) -> str:
        return (
            f"<speak version='1.0' xml:lang='{self._settings.language}' xmlns='http://www.w3.org/2001/10/synthesis'>"
            f"<voice name='{self._settings.voice}'><break time='{WARM_UP_BREAK_MS}ms'/></voice></speak>"
        )

    async def _warm(self) -> None:
        self._muted = True
        try:
            future = self._speech_synthesizer.speak_ssml_async(self._warm_up_ssml())
            await asyncio.to_thread(future.get)
        except Exception as e:  # a failed warm-up only costs the latency it was meant to save
            logger.warning(f"{self}: warm-up failed: {e}")
        finally:
            self._muted = False
            self._warming = None

    async def _wait_for_warm_up(self) -> None:
        if self._warming is not None:
            await asyncio.wait({self._warming})  # not `await task`: cancelling a reply mustn't cancel the warm-up

    # ── Synthesis ─────────────────────────────────────────────────────────────
    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        await self._wait_for_warm_up()
        self._synthesizing = True
        try:
            async for frame in super().run_tts(text, context_id):
                yield frame
        finally:
            self._synthesizing = False

    async def _handle_interruption(self, frame: InterruptionFrame, direction: FrameDirection):
        if self._synthesizing:
            await super()._handle_interruption(frame, direction)  # stops Azure, which drops its connection
            self._warm_up()
            return
        # Nothing to stop: skip Azure's stop_speaking and keep the connection.
        await super(AzureTTSService, self)._handle_interruption(frame, direction)
        await self.stop_all_metrics()
        self._reset_state()
        for queue in (self._audio_queue, self._word_boundary_queue):
            while not queue.empty():
                queue.get_nowait()
                queue.task_done()

    # ── Azure's callbacks, ignored while warming ──────────────────────────────
    def _handle_synthesizing(self, evt):
        if not self._muted:
            super()._handle_synthesizing(evt)

    def _handle_word_boundary(self, evt):
        if not self._muted:
            super()._handle_word_boundary(evt)

    def _handle_completed(self, evt):
        if not self._muted:
            super()._handle_completed(evt)

    def _handle_canceled(self, evt):
        if not self._muted:
            super()._handle_canceled(evt)
