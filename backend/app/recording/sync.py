"""
Keeps the call's clock and the recording's timeline in step.

The turn log is timed on the call's clock, but the recording isn't simply
"seconds since start": Pipecat's AudioBufferProcessor pads the caller's
track with silence whenever the agent's track runs ahead (and the other way
round), so a moment on the clock drifts away from the same moment in the
file by a few hundred milliseconds over a call. Smart Turn's verdicts change
with tens of milliseconds of audio, so datasets need the exact spot.

  AudioClock  sits just before turn detection, starts the clock at the
              caller's first audio, and stamps each caller audio frame with
              the clock time turn detection sees it.
  the recorder (CallRecorder) notes where each stamped frame ends up in the
              file, and keeps `sync`: [[clock, offset], ...], a new entry
              whenever the offset moves by more than SYNC_STEP_SECS.
  to_file()   turns a clock time into a file position with that list.
"""
from __future__ import annotations

from bisect import bisect_right
from typing import List, Optional, Sequence

from pipecat.frames.frames import Frame, InputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from app.core.call_record import CallRecord

CLOCK_KEY = "conversa_clock"
SYNC_STEP_SECS = 0.03


class AudioClock(FrameProcessor):
    """Stamps the caller's audio with the call clock as turn detection gets it."""

    def __init__(self, record: CallRecord, **kwargs):
        super().__init__(**kwargs)
        self._record = record

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self._record.mark_clock()  # the call's clock starts at the caller's first audio
            frame.metadata[CLOCK_KEY] = self._record.elapsed()
        await self.push_frame(frame, direction)


def to_file(t: float, sync: Optional[Sequence[Sequence[float]]]) -> float:
    """The recording position of clock time `t`."""
    if not sync:
        return t
    clocks = [c for c, _ in sync]
    i = max(bisect_right(clocks, t) - 1, 0)
    return max(t + sync[i][1], 0.0)


def window_to_file(window: List[float], sync: Optional[Sequence[Sequence[float]]]) -> List[float]:
    return [round(to_file(window[0], sync), 3), round(to_file(window[1], sync), 3)]
