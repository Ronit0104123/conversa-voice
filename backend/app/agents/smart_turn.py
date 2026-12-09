"""
Pipecat's local Smart Turn v3 analyzer, reporting exactly which audio it
judged: each verdict covers the caller's audio up to the last chunk in its
buffer, and Pipecat stamps every chunk with the moment it arrived. The turn
log keeps that moment (`heard_until`), so a dataset can cut the same audio
out of the recording.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3


class TimedSmartTurn(LocalSmartTurnAnalyzerV3):
    def __init__(self, *, on_judged: Optional[Callable[[float], None]] = None, **kwargs: Any):
        super().__init__(**kwargs)
        self._on_judged = on_judged

    def _process_speech_segment(self, audio_buffer):
        # Runs on the model's thread, before the verdict is published.
        if audio_buffer and self._on_judged is not None:
            self._on_judged(audio_buffer[-1][0])  # time.monotonic() when the last chunk arrived
        return super()._process_speech_segment(audio_buffer)
