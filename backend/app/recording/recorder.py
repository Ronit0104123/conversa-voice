"""
Records a call as one stereo FLAC: the caller on the left channel, the agent
on the right.

Pipecat's AudioBufferProcessor keeps the two tracks aligned in time (it pads
whichever side is quiet with silence) and hands over a chunk every couple of
seconds. Each chunk is appended to the file as it arrives, so memory stays
flat however long the call is, and a crash mid-call still leaves the audio
up to that point.

The recorder also starts the call's clock (CallRecord.mark_clock) at the
moment the file starts, so the turn log's timestamps are positions in this
file and any turn can be cut out of it later (app/recording/clips.py).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf
import structlog
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor

from app.core.call_record import CallRecord

logger = structlog.get_logger(__name__)

CHUNK_SECS = 2
CHANNELS = ["caller", "agent"]


class FlacWriter:
    """Appends aligned caller/agent PCM (16-bit mono each) to a stereo FLAC."""

    def __init__(self, path: Path, sample_rate: int) -> None:
        self.path = path
        self.sample_rate = sample_rate
        self.frames = 0
        self._file: Optional[sf.SoundFile] = None

    def write(self, caller: bytes, agent: bytes) -> None:
        left = np.frombuffer(caller, dtype=np.int16)
        right = np.frombuffer(agent, dtype=np.int16)
        n = max(len(left), len(right))
        if n == 0:
            return
        stereo = np.zeros((n, 2), dtype=np.int16)
        stereo[: len(left), 0] = left
        stereo[: len(right), 1] = right
        if self._file is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = sf.SoundFile(
                self.path, mode="w", samplerate=self.sample_rate, channels=2, format="FLAC", subtype="PCM_16"
            )
        self._file.write(stereo)
        self.frames += n

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    @property
    def duration_secs(self) -> float:
        return self.frames / self.sample_rate if self.sample_rate else 0.0


class CallRecorder(AudioBufferProcessor):
    """Place after transport.output(): it sees the caller's audio and the
    agent's audio as it is played."""

    def __init__(self, record: CallRecord, path: Path, sample_rate: int) -> None:
        super().__init__(
            sample_rate=sample_rate,
            num_channels=2,
            buffer_size=sample_rate * 2 * CHUNK_SECS,  # bytes of one track
            auto_start_recording=True,
        )
        self._record = record
        self._writer = FlacWriter(path, sample_rate)

        @self.event_handler("on_track_audio_data")
        async def _append(_proc, caller: bytes, agent: bytes, _rate: int, _channels: int) -> None:
            # Synchronous on purpose: handlers run as tasks, and writing before
            # any await keeps the chunks in the order they were produced.
            try:
                self._writer.write(caller, agent)
            except Exception:
                logger.exception("recording.write_failed", path=str(path))

    async def start_recording(self):
        self._record.mark_clock()  # turn timestamps count from the file's first sample
        await super().start_recording()

    def finish(self) -> None:
        """Close the file and note it on the call record (after the pipeline ends)."""
        self._writer.close()
        if self._writer.frames:
            self._record.recording = {
                "file": self._writer.path.name,
                "sample_rate": self._writer.sample_rate,
                "channels": CHANNELS,
                "duration_secs": round(self._writer.duration_secs, 2),
            }
            logger.info("call.recorded", path=str(self._writer.path), secs=round(self._writer.duration_secs, 1))
