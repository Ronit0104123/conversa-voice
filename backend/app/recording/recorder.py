"""
Records a call as one stereo FLAC: the caller on the left channel, the agent
on the right.

Pipecat's AudioBufferProcessor keeps the two tracks aligned in time (it pads
whichever side is quiet with silence) and hands over a chunk every couple of
seconds. Each chunk is appended to the file as it arrives, so memory stays
flat however long the call is, and a crash mid-call still leaves the audio
up to that point.

It also notes where the caller's audio lands in the file against the call's
clock (`sync`, see app/recording/sync.py), so any turn in the turn log can be
cut out of the file at the exact spot (app/recording/clips.py).
"""
from __future__ import annotations

import statistics
from collections import deque
from pathlib import Path
from typing import List, Optional

import numpy as np
import soundfile as sf
import structlog
from pipecat.frames.frames import Frame, InputAudioRawFrame
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.processors.frame_processor import FrameDirection

from app.core.call_record import CallRecord
from app.recording.sync import CLOCK_KEY, SYNC_STEP_SECS

logger = structlog.get_logger(__name__)

CHUNK_SECS = 2
SYNC_WINDOW = 25  # frames (~0.5 s) whose median offset is compared: arrival jitter isn't drift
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
        self._track_bytes = 0  # bytes of one track already handed to the writer
        self._flushes = 0
        self._recent: deque = deque(maxlen=SYNC_WINDOW)  # (clock, offset) of the latest frames
        self.sync: List[List[float]] = []

        @self.event_handler("on_track_audio_data")
        async def _append(_proc, caller: bytes, agent: bytes, _rate: int, _channels: int) -> None:
            # Synchronous on purpose: handlers run as tasks, and writing before
            # any await keeps the chunks in the order they were produced.
            try:
                self._writer.write(caller, agent)
            except Exception:
                logger.exception("recording.write_failed", path=str(path))

    def _reset_primary_audio_buffers(self):
        # Called right after a chunk is handed over (both tracks padded to the
        # same length), and on start/stop with empty buffers.
        self._track_bytes += max(len(self._user_audio_buffer), len(self._bot_audio_buffer))
        self._flushes += 1
        super()._reset_primary_audio_buffers()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        flushes = self._flushes
        await super().process_frame(frame, direction)
        clock = frame.metadata.get(CLOCK_KEY) if isinstance(frame, InputAudioRawFrame) else None
        # A chunk handed over during this frame may have padded the caller's
        # track after it, so its end isn't known exactly: skip that one.
        if clock is not None and self._recording and self._flushes == flushes and self.sample_rate:
            file_end = (self._track_bytes + len(self._user_audio_buffer)) / (2 * self.sample_rate)
            self._note_offset(clock, file_end - clock)

    def _note_offset(self, clock: float, offset: float) -> None:
        self._recent.append((clock, offset))
        median = statistics.median(o for _, o in self._recent)
        if self.sync and abs(median - self.sync[-1][1]) <= SYNC_STEP_SECS:
            return
        # The shift began at the first of the latest frames that has it.
        since = clock
        for c, o in reversed(self._recent):
            if abs(o - median) > SYNC_STEP_SECS:
                break
            since = c
        if self.sync:
            since = max(since, self.sync[-1][0] + 0.001)
        self.sync.append([round(since, 3), round(median, 3)])

    def finish(self) -> None:
        """Close the file and note it on the call record (after the pipeline ends)."""
        self._writer.close()
        if self._writer.frames:
            self._record.recording = {
                "file": self._writer.path.name,
                "sample_rate": self._writer.sample_rate,
                "channels": CHANNELS,
                "duration_secs": round(self._writer.duration_secs, 2),
                # clock time → file position (app/recording/sync.py)
                "sync": self.sync,
            }
            logger.info("call.recorded", path=str(self._writer.path), secs=round(self._writer.duration_secs, 1))
