"""
Replay a recorded call through VAD and Smart Turn with other turn settings,
to see what they would have done.

The caller's side of the recording goes through the same steps as on the
live call, with Pipecat's own models:

  1. Silero scores every 32 ms of audio (once per call: the scores don't
     depend on the settings);
  2. VAD's state machine turns the scores into speech spans, with the
     candidate `vad_stop_secs`;
  3. at each VAD stop Smart Turn judges the audio it would have buffered,
     and if it says "not done" the turn still ends once the silence runs
     `smart_turn_max_wait_secs` past the stop.

The verdicts are then held against what the caller really did on the call
(`caller_turns`): ending a turn before they were done is a cut-off; after
they were done, the time it took is the wait.

A replay assumes the caller would have spoken exactly as they did. That is
true up to the first point where the settings change what the agent does,
so the numbers are for comparing settings, not promises.
"""
from __future__ import annotations

import math
from statistics import mean
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from pipecat.audio.vad.vad_analyzer import VAD_MIN_VOLUME

from app.quality.dataset import MODEL_WINDOW_SECS, PRE_SPEECH_SECS
from app.quality.turn_bench import THRESHOLD
from app.recording.sync import to_file

FRAME_SECS = 0.032  # one Silero frame: 512 samples at 16 kHz, 256 at 8 kHz
MODEL_RESET_SECS = 5.0  # Pipecat resets Silero's state every 5 s of (live) audio
EDGE_SECS = 0.05  # slack when comparing replayed times with the live log's
LATE_RESUME_SECS = 0.3  # an end this soon after the caller spoke again still counts as the end

Span = Tuple[float, float]  # (VAD reported speech, VAD reported silence), seconds into the audio
Predict = Callable[[float, float], float]  # (window start, end) -> P(caller is done)


# ── 1. Silero ─────────────────────────────────────────────────────────────────
def vad_scores(audio: np.ndarray, sample_rate: int) -> Tuple[np.ndarray, np.ndarray]:
    """Silero's confidence and Pipecat's smoothed volume for every frame of
    int16 `audio` (8 or 16 kHz), as the live VAD analyzer computes them."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer

    vad = SileroVADAnalyzer()
    vad.set_sample_rate(sample_rate)  # what the pipeline does at start
    size = vad.num_frames_required()
    count = len(audio) // size
    reset_every = max(1, round(MODEL_RESET_SECS / FRAME_SECS))
    confidence = np.zeros(count, dtype=np.float32)
    volume = np.zeros(count, dtype=np.float32)
    for i in range(count):
        chunk = audio[i * size : (i + 1) * size]
        confidence[i] = np.ravel(vad._model(chunk.astype(np.float32) / 32768.0, sample_rate))[0]
        if i % reset_every == 0:
            vad._model.reset_states()
        volume[i] = vad._prev_volume = vad._get_smoothed_volume(chunk.tobytes())
    return confidence, volume


# ── 2. VAD ────────────────────────────────────────────────────────────────────
def vad_spans(
    confidence: Sequence[float],
    volume: Sequence[float],
    *,
    threshold: float,
    start_secs: float,
    stop_secs: float,
    min_volume: float = VAD_MIN_VOLUME,
) -> List[Span]:
    """When VAD would have reported the caller starting and stopping: the
    state machine of Pipecat's VADAnalyzer, run over precomputed scores."""
    start_frames = round(start_secs / FRAME_SECS)
    stop_frames = round(stop_secs / FRAME_SECS)
    spans: List[Span] = []
    state, starting, stopping = "quiet", 0, 0
    began = 0.0
    for i, (conf, vol) in enumerate(zip(confidence, volume)):
        speaking = conf >= threshold and vol >= min_volume
        if speaking:
            if state == "quiet":
                state, starting = "starting", 1
            elif state == "starting":
                starting += 1
            elif state == "stopping":
                state, stopping = "speaking", 0
        elif state == "starting":
            state, starting = "quiet", 0
        elif state == "speaking":
            state, stopping = "stopping", 1
        elif state == "stopping":
            stopping += 1
        now = (i + 1) * FRAME_SECS
        if state == "starting" and starting >= start_frames:
            state, starting, began = "speaking", 0, now
        if state == "stopping" and stopping >= stop_frames:
            state, stopping = "quiet", 0
            spans.append((round(began, 3), round(now, 3)))
    return spans


# ── 3. Smart Turn and the wait cap ────────────────────────────────────────────
def simulate(
    spans: Sequence[Span], predict: Predict, *, start_secs: float, max_wait_secs: float, audio_end: float
) -> List[Dict[str, Any]]:
    """Where the caller's turns would have ended: [{"at", "by", "p"}], `by`
    being "model" (Smart Turn said done at a VAD stop) or "wait_cap"."""
    ends: List[Dict[str, Any]] = []
    turn_start: Optional[float] = None  # when Smart Turn's buffer started hearing speech
    for i, (start, stop) in enumerate(spans):
        if turn_start is None:
            turn_start = start
        # Pipecat keeps pre_speech_ms + VAD's start_secs before the speech
        # began, and judges at most the last 8 s.
        window_start = max(0.0, turn_start - PRE_SPEECH_SECS - start_secs, stop - MODEL_WINDOW_SECS)
        p = predict(window_start, stop)
        resumed = spans[i + 1][0] if i + 1 < len(spans) else math.inf
        if p > THRESHOLD:
            ends.append({"at": stop, "by": "model", "p": round(p, 3)})
        elif stop + max_wait_secs < resumed and stop + max_wait_secs <= audio_end:
            ends.append({"at": round(stop + max_wait_secs, 3), "by": "wait_cap", "p": round(p, 3)})
        else:
            continue  # the caller spoke again before the wait ran out: same turn
        turn_start = None
    return ends


# ── What the caller really did ────────────────────────────────────────────────
def _went_on(turn: Dict[str, Any], labels: Dict[Tuple[int, str], str], cut_offs: set) -> Optional[bool]:
    """Was the caller still talking when the live call ended this turn?
    A reviewer's answer wins over the cut_off flag; None = unsure."""
    answer = labels.get((turn["index"], "cut_off"))
    if answer == "unsure":
        return None
    if answer in ("complete", "incomplete"):
        return answer == "incomplete"
    return turn["index"] in cut_offs


def caller_turns(call: Dict[str, Any], audio_end: float) -> List[Dict[str, Any]]:
    """The caller's real turns, in recording time: each from the first speech
    until they were done, merging live turns that cut them off.
    [{"start", "end" (last speech), "next" (when they spoke again), "turns", "skip"}]
    `skip`: no ground truth (a hang-up, or a reviewer was unsure)."""
    log = call.get("turn_log") or {}
    sync = (call.get("recording") or {}).get("sync")
    labels = {(lb["turn"], lb["flag"]): lb.get("answer") for lb in call.get("labels") or [] if "turn" in lb}
    cut_offs = {f["turn"] for f in call.get("flags") or [] if f.get("type") == "cut_off"}
    turns = sorted((t for t in log.get("turns") or [] if t.get("speech") and "index" in t), key=lambda t: t["index"])

    out: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for turn in turns:
        if current is None:
            current = {"start": round(to_file(turn["speech"][0][0], sync), 3), "turns": [], "skip": False}
        current["end"] = round(to_file(turn["speech"][-1][1], sync), 3)
        current["turns"].append(turn["index"])
        went_on = _went_on(turn, labels, cut_offs)
        if went_on is None or turn.get("ended_by") == "hangup":
            current["skip"] = True
        if went_on:
            continue
        out.append(current)
        current = None
    if current is not None:
        current["skip"] = True  # cut off, then the call ended
        out.append(current)
    for i, turn in enumerate(out):
        turn["next"] = out[i + 1]["start"] if i + 1 < len(out) else audio_end
    return out


def _decided_at(turn: Dict[str, Any]) -> Optional[float]:
    """When the live call decided the turn was over: Smart Turn's last verdict,
    or the end (wait cap). The turn itself ends a little later, once the
    transcript is in, which a replay doesn't model."""
    preds = turn.get("predictions") or []
    if turn.get("ended_by") == "model" and preds:
        return preds[-1].get("heard_until", preds[-1]["at"])
    return turn.get("end")


def live_outcomes(call: Dict[str, Any], turns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What the live call did on the same turns, to check a replay of the
    current settings against."""
    log_turns = {t["index"]: t for t in (call.get("turn_log") or {}).get("turns") or [] if "index" in t}
    sync = (call.get("recording") or {}).get("sync")
    out = []
    for turn in turns:
        if turn["skip"]:
            continue
        last = log_turns.get(turn["turns"][-1]) or {}
        decided = _decided_at(last)
        wait = None if decided is None else max(0.0, to_file(decided, sync) - turn["end"])
        out.append({"cut_off": len(turn["turns"]) > 1, "wait": wait, "by": last.get("ended_by")})
    return out


# ── Scoring ───────────────────────────────────────────────────────────────────
def score(turns: List[Dict[str, Any]], ends: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One outcome per real turn: was the caller cut off, how long did the
    agent wait after they were done, and what ended the turn."""
    out = []
    for turn in turns:
        if turn["skip"]:
            continue
        cut_off = any(turn["start"] < e["at"] < turn["end"] - EDGE_SECS for e in ends)
        final = next((e for e in ends if turn["end"] - EDGE_SECS <= e["at"] < turn["next"] + LATE_RESUME_SECS), None)
        if final is None:
            # Still waiting when the caller spoke again: at least that long.
            out.append({"cut_off": cut_off, "wait": max(0.0, turn["next"] - turn["end"]), "by": "caller_spoke"})
        else:
            out.append({"cut_off": cut_off, "wait": max(0.0, final["at"] - turn["end"]), "by": final["by"]})
    return out


def _percentile(values: List[float], q: float) -> Optional[float]:
    return float(np.percentile(values, q)) if values else None


def _ms(secs: Optional[float]) -> Optional[int]:
    return None if secs is None else round(secs * 1000)


def summarize(outcomes: List[Dict[str, Any]], cut_off_cost_secs: float) -> Dict[str, Any]:
    """Rates and waits over outcomes; `cost` (seconds) is the mean wait plus
    `cut_off_cost_secs` for every cut-off, the number settings are ranked by."""
    waits = [o["wait"] for o in outcomes if o.get("wait") is not None]
    cut = sum(1 for o in outcomes if o["cut_off"])
    n = len(outcomes)
    rate = cut / n if n else None
    by_model = sum(1 for o in outcomes if o.get("by") == "model")
    return {
        "turns": n,
        "cut_offs": cut,
        "cut_off_rate": None if rate is None else round(rate, 4),
        "wait_p50_ms": _ms(_percentile(waits, 50)),
        "wait_p90_ms": _ms(_percentile(waits, 90)),
        "wait_mean_ms": _ms(mean(waits)) if waits else None,
        "ended_by_model": round(by_model / n, 4) if n else None,
        "cost": round(mean(waits) + cut_off_cost_secs * rate, 4) if waits and rate is not None else None,
    }
