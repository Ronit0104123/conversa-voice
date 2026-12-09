"""
Suggest an agent's turn settings from its own calls.

Every recorded call is replayed (app/quality/turn_replay.py) under a grid of
`vad_stop_secs` x `smart_turn_max_wait_secs`, with the agent's other turn
settings and Smart Turn model. Each setting gets a cut-off rate and the
waits after callers finished; they are ranked by

    cost = mean wait + CUT_OFF_COST_SECS x cut-off rate

so one cut-off weighs as much as making every caller wait 2 s longer. The
best setting is suggested when it beats the current one by a margin, on
enough turns.

Silero's scores and Smart Turn's verdicts are cached per call, so running
it again (or with other settings) only pays for what changed.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np
import soundfile as sf
import soxr

from app.agents.schema import TurnTakingConfig
from app.agents.turn_models import resolve
from app.quality.turn_bench import TurnModel
from app.quality.turn_replay import caller_turns, live_outcomes, score, simulate, summarize, vad_scores, vad_spans
from app.recording.store import recording_path

VAD_STOP_CHOICES = (0.2, 0.3, 0.5)
MAX_WAIT_CHOICES = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0)
CUT_OFF_COST_SECS = 2.0
MIN_TURNS = 20  # fewer caller turns than this and the rates are noise
MIN_GAIN_SECS = 0.05  # don't suggest a change worth less than 50 ms of cost
MAX_CALLS = 30
MODEL_RATE = 16000

Setting = Tuple[float, float]  # (vad_stop_secs, smart_turn_max_wait_secs)
Progress = Callable[[int, int], None]


class _Lru(OrderedDict):
    def __init__(self, size: int):
        super().__init__()
        self.size = size

    def remember(self, key: Any, make: Callable[[], Any]) -> Any:
        if key in self:
            self.move_to_end(key)
            return self[key]
        value = self[key] = make()
        if len(self) > self.size:
            self.popitem(last=False)
        return value


_SCORES = _Lru(256)  # call id -> Silero (confidence, volume)
_VERDICTS = _Lru(256)  # (model, call id) -> {(start, end sample): P(done)}


def read_caller(path: Path) -> Tuple[np.ndarray, int]:
    """The caller's track as int16, at 8 or 16 kHz like the live VAD heard it."""
    audio, rate = sf.read(str(path), dtype="int16", always_2d=True)
    track = audio[:, 0]
    if rate not in (8000, 16000):
        track = soxr.resample(track.astype(np.float32) / 32768.0, rate, MODEL_RATE)
        track, rate = np.clip(track * 32768.0, -32768, 32767).astype(np.int16), MODEL_RATE
    return np.ascontiguousarray(track), rate


class CallReplay:
    """One recorded call, ready to replay under any setting."""

    def __init__(
        self,
        call: Dict[str, Any],
        audio: np.ndarray,
        sample_rate: int,
        judge: Callable[[np.ndarray], float],
        model_name: str = "",
    ):
        self.call = call
        self.rate = sample_rate
        self.audio_end = len(audio) / sample_rate
        self.turns = caller_turns(call, self.audio_end)
        self._audio = audio
        self._judge = judge
        self._scores = _SCORES.remember(call["id"], lambda: vad_scores(audio, sample_rate))
        self._verdicts: Dict[Tuple[int, int], float] = _VERDICTS.remember((model_name, call["id"]), dict)

    def predict(self, start: float, end: float) -> float:
        key = (int(round(start * self.rate)), int(round(end * self.rate)))
        if key not in self._verdicts:
            window = self._audio[key[0] : key[1]].astype(np.float32) / 32768.0
            if self.rate != MODEL_RATE:
                window = soxr.resample(window, self.rate, MODEL_RATE)
            self._verdicts[key] = self._judge(window)
        return self._verdicts[key]

    def outcomes(self, cfg: TurnTakingConfig, setting: Setting) -> List[Dict[str, Any]]:
        vad_stop, max_wait = setting
        confidence, volume = self._scores
        spans = vad_spans(confidence, volume, threshold=cfg.vad_confidence, start_secs=cfg.vad_start_secs, stop_secs=vad_stop)
        ends = simulate(spans, self.predict, start_secs=cfg.vad_start_secs, max_wait_secs=max_wait, audio_end=self.audio_end)
        return score(self.turns, ends)


def grid(cfg: TurnTakingConfig) -> List[Setting]:
    stops = sorted(set(VAD_STOP_CHOICES) | {cfg.vad_stop_secs})
    waits = sorted(set(MAX_WAIT_CHOICES) | {cfg.smart_turn_max_wait_secs})
    return [(s, w) for s in stops for w in waits]


def suggest(rows: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], str]:
    """(the setting to switch to, or None; why). `rows` best first."""
    current = next(r for r in rows if r["current"])
    if current["turns"] < MIN_TURNS:
        return None, f"Needs at least {MIN_TURNS} caller turns from recorded calls; found {current['turns']}."
    best = rows[0]
    if best["current"] or best["cost"] is None or current["cost"] - best["cost"] < MIN_GAIN_SECS:
        return None, "The current settings are already the best of those tried."
    return best, "Fewer cut-offs or shorter waits than the current settings on the same calls."


def tune(replays: Iterable[CallReplay], cfg: TurnTakingConfig, progress: Optional[Progress] = None, total: int = 0) -> Dict[str, Any]:
    """Replay every call under every setting of the grid."""
    settings = grid(cfg)
    current: Setting = (cfg.vad_stop_secs, cfg.smart_turn_max_wait_secs)
    outcomes: Dict[Setting, List[Dict[str, Any]]] = {s: [] for s in settings}
    live: List[Dict[str, Any]] = []
    calls = 0
    for replay in replays:
        for setting in settings:
            outcomes[setting] += replay.outcomes(cfg, setting)
        live += live_outcomes(replay.call, replay.turns)
        calls += 1
        if progress:
            progress(calls, total)
    rows = [
        {"vad_stop_secs": s, "smart_turn_max_wait_secs": w, "current": (s, w) == current, **summarize(outcomes[(s, w)], CUT_OFF_COST_SECS)}
        for s, w in settings
    ]
    # Best first; on a tie the current setting wins (no change for nothing).
    rows.sort(key=lambda r: (r["cost"] is None, r["cost"] or 0.0, not r["current"]))
    suggestion, reason = suggest(rows)
    return {
        "calls": calls,
        "turns": rows[0]["turns"] if rows else 0,
        "current": {"vad_stop_secs": current[0], "smart_turn_max_wait_secs": current[1]},
        "live": summarize(live, CUT_OFF_COST_SECS),
        "rows": rows,
        "suggestion": suggestion,
        "reason": reason,
        "cut_off_cost_secs": CUT_OFF_COST_SECS,
    }


def replays_from_disk(calls: List[Dict[str, Any]], model: TurnModel) -> Iterator[CallReplay]:
    """Lazily load each call's recording (calls without one are skipped)."""
    for call in calls:
        path = recording_path(call["id"])
        if path is None or not path.exists():
            continue
        audio, rate = read_caller(path)
        yield CallReplay(call, audio, rate, model.probability, model.name)


def run(calls: List[Dict[str, Any]], cfg: TurnTakingConfig, progress: Optional[Progress] = None) -> Dict[str, Any]:
    """Tune on these recorded calls with the agent's Smart Turn model (the
    bundled one if its file is gone, as on a live call)."""
    model = TurnModel(cfg.smart_turn_model if resolve(cfg.smart_turn_model) else "")
    result = tune(replays_from_disk(calls, model), cfg, progress, total=len(calls))
    return {
        **result,
        "model": model.name,
        "skipped_calls": len(calls) - result["calls"],
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }
