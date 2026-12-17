import numpy as np
import pytest
from pipecat.audio.vad.vad_analyzer import VADParams, VADState

from app.agents.early_pause import EarlyPauseVAD


class Scripted(EarlyPauseVAD):
    """Silero's confidence replaced by a script: 1 for speech, 0 for silence."""

    def __init__(self, script, **kwargs):
        super().__init__(params=VADParams(confidence=0.5, start_secs=0.064, stop_secs=0.2, min_volume=0.0), **kwargs)
        self.set_sample_rate(16000)
        self._script = iter(script)

    def voice_confidence(self, buffer):
        return next(self._script)

    def _get_smoothed_volume(self, audio):
        return 1.0


async def run(script):
    vad = Scripted(script)
    heard = []

    async def pause():
        heard.append(("pause", vad._vad_stopping_count))

    async def resume():
        heard.append(("resume", None))

    vad.on_pause, vad.on_resume = pause, resume
    frame = np.zeros(vad.num_frames_required(), dtype=np.int16).tobytes()
    states = [await vad.analyze_audio(frame) for _ in script]
    return heard, states


async def test_a_short_pause_is_reported_before_the_stop():
    heard, states = await run([1] * 5 + [0] * 8)
    assert heard == [("pause", 4)]  # 4 frames of 32 ms ≥ 0.1 s, once
    assert states[-1] == VADState.QUIET


async def test_going_on_after_a_short_pause_is_reported():
    heard, _ = await run([1] * 5 + [0] * 4 + [1] * 3)
    assert heard == [("pause", 4), ("resume", None)]


async def test_a_blip_of_silence_is_not_a_pause():
    heard, _ = await run([1] * 5 + [0, 0] + [1] * 3)
    assert heard == []
