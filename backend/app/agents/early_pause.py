"""
Silero VAD that also says when the caller has paused for a moment.

The turn still ends on the VAD's ordinary stop (`vad_stop_secs`, 0.2 s) and
Smart Turn's verdict. But the reply's critical path is the LLM's first token
(0.6-0.8 s from our servers), and it could only start at that stop. At a
shorter pause (EARLY_PAUSE_SECS) the turn strategy speculates the reply and
Deepgram is asked to finalize, so the reply and the caller's last words are
already on their way when the stop comes. If the caller goes on before the
stop, the speculation is withdrawn; a held reply is never heard unless the
turn ends on exactly the words it answers (app/agents/speculation.py).
"""
from __future__ import annotations

from typing import Awaitable, Callable, Optional

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADState

EARLY_PAUSE_SECS = 0.1

Hook = Callable[[], Awaitable[None]]


class EarlyPauseVAD(SileroVADAnalyzer):
    def __init__(self, *, early_secs: float = EARLY_PAUSE_SECS, **kwargs):
        super().__init__(**kwargs)
        self._early_secs = early_secs
        self._paused = False
        self.on_pause: Optional[Hook] = None
        self.on_resume: Optional[Hook] = None

    def _quiet_secs(self) -> float:
        return self._vad_stopping_count * self.num_frames_required() / self.sample_rate

    async def analyze_audio(self, buffer: bytes) -> VADState:
        state = await super().analyze_audio(buffer)
        if state == VADState.STOPPING:
            # Only useful before the ordinary stop, which handles itself.
            if not self._paused and self._early_secs < self.params.stop_secs and self._quiet_secs() >= self._early_secs:
                self._paused = True
                if self.on_pause is not None:
                    await self.on_pause()
        elif self._paused:
            self._paused = False
            # SPEAKING: the caller went on before the stop. QUIET: the stop
            # itself, which the strategy handles as an ordinary pause.
            if state == VADState.SPEAKING and self.on_resume is not None:
                await self.on_resume()
        return state
