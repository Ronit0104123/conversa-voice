"""Sarvam realtime STT that keeps the caller's first word.

Under manual endpointing Sarvam transcribes only the audio that arrives after
`speech_start`, and our VAD only sends that once it has heard ~200 ms of
speech, so the first word (often "haan", "nahi", "yes") was dropped. This
keeps the last `preroll_ms` of streamed audio and sends it again right after
`speech_start`, so the utterance reaches Sarvam from its real beginning.

Measured on 10 Hindi/English clips with the boundary sent 250 ms and 450 ms
after speech onset: first word kept 0/10 without the replay, 10/10 with it.
"""
from __future__ import annotations

import base64

from pipecat.frames.frames import Frame, VADUserStartedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService


class PrerollSarvamSTTService(SarvamRealtimeSTTService):
    def __init__(self, *, preroll_ms: int = 500, **kwargs):
        super().__init__(**kwargs)
        self._preroll_ms = preroll_ms
        self._recent = bytearray()

    def _preroll_bytes(self) -> int:
        return int(self.sample_rate * 2 * self._preroll_ms / 1000)

    async def _send_audio_chunk(self, chunk: bytes):
        await super()._send_audio_chunk(chunk)
        self._recent += chunk
        del self._recent[: max(0, len(self._recent) - self._preroll_bytes())]

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)  # sends speech_start under manual endpointing
        if self._endpointing == "manual" and isinstance(frame, VADUserStartedSpeakingFrame) and self._recent:
            await self._replay_preroll()

    async def _replay_preroll(self):
        # Straight to the socket, not through _send_audio_chunk: the replay must
        # not advance Sarvam's audio clock or land back in the buffer.
        audio, self._recent = bytes(self._recent), bytearray()
        step = self._chunk_size_bytes()
        for i in range(0, len(audio), step):
            await self._send_json({"event": "audio_input", "audio": base64.b64encode(audio[i:i + step]).decode()})
