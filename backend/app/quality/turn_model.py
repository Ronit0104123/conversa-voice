"""
Smart Turn run on recorded audio outside a call: by the turn-settings replay
(app/quality/turn_replay.py) and the retraining benchmark (turn_training.py).

It goes through Pipecat's own analyzer (`_predict_endpoint`: the last 8 s,
Whisper features, ONNX), so its verdicts are the ones a call gets.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np

from app.agents.turn_models import BUNDLED, resolve

THRESHOLD = 0.5  # Pipecat's: probability > 0.5 means done
# What the model hears at a pause: from just before the speech began, at most the last 8 s.
MODEL_WINDOW_SECS = 8.0
PRE_SPEECH_SECS = 0.5


class TurnModel:
    """`name` is what an agent's config says, resolved as on a call ("" = the
    bundled model). `path` loads a file directly, to benchmark a candidate."""

    def __init__(self, name: str = "", *, path: Optional[str] = None):
        from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

        path = path or resolve(name)
        self.name = Path(path).stem if path else BUNDLED
        self._analyzer = LocalSmartTurnAnalyzerV3(smart_turn_model_path=path)

    def probability(self, audio: np.ndarray) -> float:
        return float(self._analyzer._predict_endpoint(audio)["probability"])
