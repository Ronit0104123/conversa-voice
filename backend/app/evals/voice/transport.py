"""
A transport with a simulated caller on the other end, in real time.

The input streams 20 ms frames without a break, as a phone line does: the
caller's speech while they talk, silence otherwise, so the VAD hears pauses
and the end of each turn. The output plays the agent's audio at real-time
pace into nowhere, so turn detection, barge-in and the call's clock see the
same timing as on a call.
"""
from __future__ import annotations

import asyncio
import time
from typing import Optional

import numpy as np
from pipecat.frames.frames import CancelFrame, EndFrame, InputAudioRawFrame, OutputAudioRawFrame, StartFrame
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import BaseTransport, TransportParams

FRAME_SECS = 0.02


class LineTiming:
    """One clock for caller audio sent and agent audio played in scripted calls.

    Keep one entry per expected caller line, even if it gets no audible answer.
    A pause within dictation does not create a second line. Overlap and cut-ins
    are graded separately by the existing playback checks.
    """

    def __init__(self):
        self.gaps_ms: list[float | None] = []
        self._end: float | None = None
        self._expected = False

    def begin(self, expect_heard: bool):
        self._end = None
        self._expected = expect_heard
        if expect_heard:
            self.gaps_ms.append(None)

    @staticmethod
    def _sound(pcm: bytes) -> np.ndarray:
        samples = np.frombuffer(pcm, dtype="<i2")
        return np.flatnonzero((samples >= 300) | (samples <= -300))

    def sent(self, pcm: bytes, rate: int, at: float):
        if self._expected and len(sound := self._sound(pcm)):
            self._end = at + (int(sound[-1]) + 1) / rate
            self.gaps_ms[-1] = None  # an earlier sound was inside this line

    def played(self, pcm: bytes, rate: int, at: float):
        if self._end is None or self.gaps_ms[-1] is not None:
            return
        sound = self._sound(pcm)
        if len(sound) and (start := at + int(sound[0]) / rate) >= self._end:
            self.gaps_ms[-1] = round(1000 * (start - self._end), 1)


class SimInput(BaseInputTransport):
    def __init__(self, params: TransportParams) -> None:
        super().__init__(params)
        self.timing: LineTiming | None = None
        self._pending = bytearray()
        self._task: Optional[asyncio.Task] = None
        self.ready = asyncio.Event()

    def say(self, pcm: bytes) -> None:
        """Queue the caller's speech (16-bit mono at the input rate)."""
        self._pending.extend(pcm)

    @property
    def speaking(self) -> bool:
        return bool(self._pending)

    async def start(self, frame: StartFrame) -> None:
        await super().start(frame)
        await self.set_transport_ready(frame)
        if self._task is None:
            self._task = self.create_task(self._stream())
        self.ready.set()

    async def _stream(self) -> None:
        size = int(self.sample_rate * FRAME_SECS) * 2
        due = time.monotonic()
        while True:
            chunk = bytes(self._pending[:size])
            del self._pending[:size]
            audio = chunk.ljust(size, b"\0")
            if self.timing and chunk:
                self.timing.sent(chunk, self.sample_rate, time.monotonic())
            await self.push_audio_frame(InputAudioRawFrame(audio=audio, sample_rate=self.sample_rate, num_channels=1))
            due += FRAME_SECS
            await asyncio.sleep(max(0.0, due - time.monotonic()))

    async def _stop_stream(self) -> None:
        if self._task is not None:
            await self.cancel_task(self._task)
            self._task = None

    async def stop(self, frame: EndFrame) -> None:
        await self._stop_stream()
        await super().stop(frame)

    async def cancel(self, frame: CancelFrame) -> None:
        await self._stop_stream()
        await super().cancel(frame)


class SimOutput(BaseOutputTransport):
    def __init__(self, params: TransportParams) -> None:
        super().__init__(params)
        self.timing: LineTiming | None = None
        self.last_audio_at = 0.0

    async def start(self, frame: StartFrame) -> None:
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def write_audio_frame(self, frame: OutputAudioRawFrame) -> bool:
        # Take as long as the audio lasts, as a real line would.
        if self.timing:
            self.timing.played(frame.audio, frame.sample_rate * frame.num_channels, time.monotonic())
        await asyncio.sleep(len(frame.audio) / (2 * frame.sample_rate * frame.num_channels))
        self.last_audio_at = time.monotonic()
        return True

    def quiet_for(self) -> float:
        """Seconds since the agent's audio last played."""
        return time.monotonic() - self.last_audio_at


class SimTransport(BaseTransport):
    def __init__(self, params: TransportParams) -> None:
        super().__init__(name="SimTransport")
        self._input = SimInput(params)
        self._output = SimOutput(params)
        self._register_event_handler("on_client_connected")
        self._register_event_handler("on_client_disconnected")

    def input(self) -> SimInput:
        return self._input

    def output(self) -> SimOutput:
        return self._output

    async def connect(self) -> None:
        await self._call_event_handler("on_client_connected", None)

    async def disconnect(self) -> None:
        await self._call_event_handler("on_client_disconnected", None)
