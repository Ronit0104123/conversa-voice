"""
Pipecat's bundled Smart Turn v3.2, run on recorded audio outside a call by
the turn-settings replay (app/quality/turn_replay.py).

It goes through Pipecat's own analyzer (`_predict_endpoint`: the last 8 s,
Whisper features, ONNX), so its verdicts are the ones a call gets.
"""
from __future__ import annotations

import numpy as np

BUNDLED = "smart-turn-v3.2"
THRESHOLD = 0.5  # Pipecat's: probability > 0.5 means done
# What the model hears at a pause: from just before the speech began, at most the last 8 s.
MODEL_WINDOW_SECS = 8.0
PRE_SPEECH_SECS = 0.5


class TurnModel:
    name = BUNDLED

    def __init__(self):
        from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

        self._analyzer = LocalSmartTurnAnalyzerV3()

    def probability(self, audio: np.ndarray) -> float:
        return float(self._analyzer._predict_endpoint(audio)["probability"])
