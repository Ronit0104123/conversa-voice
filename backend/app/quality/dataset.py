"""
Datasets from labelled calls, cut from the recordings on demand.

Smart Turn: one example per turn-end decision, in the format the
pipecat-ai/smart-turn training script reads: 16 kHz mono audio of the
caller, ending at the moment the model decided, and `endpoint_bool`
(true = the caller had finished). The audio window is what the model itself
sees: from 0.5 s before the speech began, at most the last 8 s.

  - `review` examples: a person's answer to a cut-off or late-end flag.
    These are the model's mistakes, the part worth training on.
  - `auto` examples (optional): decisions the call itself confirmed: a
    "not done" verdict after which the caller did go on, or a "done" the
    agent answered without the caller resuming. The model already gets these
    right; they keep a fine-tune from forgetting.

ASR: one test case per reviewed transcript flag: the caller's audio for the
turn, what the speech service heard, and what was said (corrected, or
confirmed right).

Both are written as Hugging Face `audiofolder` datasets: `audio/*.flac`
plus `metadata.jsonl` (`load_dataset("audiofolder", data_dir=...)`).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from app.quality.flags import RESUME_WINDOW_SECS
from app.quality.labels import ENDPOINT_FLAGS, TRANSCRIPT_FLAGS
from app.quality.turn_log import heard_until, on_recording_clock
from app.recording.clips import MODEL_RATE, encode, read_clip
from app.recording.store import recording_path
from app.recording.sync import window_to_file

MODEL_WINDOW_SECS = 8.0
PRE_SPEECH_SECS = 0.5
TURN_PAD_SECS = 0.3
LANGUAGE = "hin"  # Hinglish callers; Smart Turn's data uses ISO 639-3 codes

Sink = Callable[[str, bytes], None]


def _turns(call: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    return {t["index"]: t for t in (call.get("turn_log") or {}).get("turns") or [] if "index" in t}


def model_window(turn: Dict[str, Any], decision_at: float) -> List[float]:
    """The caller audio Smart Turn scored for its verdict at `decision_at`:
    from 0.5 s before the speech began, at most 8 s, to the VAD stop."""
    end = heard_until(turn, decision_at)
    start = turn["speech"][0][0] - PRE_SPEECH_SECS if turn.get("speech") else end - MODEL_WINDOW_SECS
    return [round(max(0.0, start, end - MODEL_WINDOW_SECS), 3), round(end, 3)]


def turn_window(turn: Dict[str, Any]) -> List[float]:
    """The caller's whole turn, padded a little (at most a minute): what its
    transcript was made from."""
    start, end = turn["speech"][0][0] - TURN_PAD_SECS, turn["speech"][-1][1] + TURN_PAD_SECS
    return [round(max(0.0, start), 3), round(min(end, start + 60), 3)]


def _sync(call: Dict[str, Any]) -> Optional[List[List[float]]]:
    return (call.get("recording") or {}).get("sync")


def _example(call: Dict[str, Any], turn: Dict[str, Any], at: float, complete: bool, source: str, flag: Optional[str] = None) -> Dict[str, Any]:
    window = model_window(turn, at)
    return {
        "call_id": call["id"],
        "agent_id": call.get("agent_id"),
        "agent_version": call.get("agent_version"),
        "turn": turn["index"],
        "decision_at": round(at, 3),
        "window": window,  # on the call's clock
        "file_window": window_to_file(window, _sync(call)),  # in the recording
        "endpoint_bool": complete,
        "source": source,
        "flag": flag,
    }


def _auto(call: Dict[str, Any], turn: Dict[str, Any], next_turn: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    preds = sorted(turn.get("predictions") or [], key=lambda p: p["at"])
    # Speech times are back-dated to when it really began, so a resumption
    # can start before a verdict that was made before VAD noticed it. What
    # counts is that the caller was still talking after the verdict.
    spoke_until = turn["speech"][-1][1] if turn.get("speech") else None
    for p in preds:
        if not p["complete"] and spoke_until is not None and spoke_until > p["at"] + 0.2:
            out.append(_example(call, turn, p["at"], False, "auto"))
    last = preds[-1] if preds else None
    resumed = next_turn["speech"][0][0] if next_turn and next_turn.get("speech") else None
    answered = bool(turn.get("reply"))
    went_on = resumed is not None and turn.get("end") is not None and resumed - turn["end"] <= RESUME_WINDOW_SECS
    if last and last["complete"] and turn.get("ended_by") == "model" and answered and not went_on:
        out.append(_example(call, turn, last["at"], True, "auto"))
    return out


def endpoint_examples(call: Dict[str, Any], include_auto: bool = False) -> List[Dict[str, Any]]:
    """Smart Turn examples from one call (no audio yet). Only calls whose turn
    log is on the recording's clock: a few tens of ms off changes what the
    model hears."""
    if not on_recording_clock(call.get("turn_log") or {}):
        return []
    turns = _turns(call)
    out = []
    for label in call.get("labels") or []:
        turn = turns.get(label.get("turn"))
        if turn and label.get("flag") in ENDPOINT_FLAGS and label.get("answer") in ("complete", "incomplete") and label.get("decision_at") is not None:
            out.append(_example(call, turn, label["decision_at"], label["answer"] == "complete", "review", label["flag"]))
    if include_auto:
        # A turn that was flagged for turn-taking is the review's to label.
        flagged = {f["turn"] for f in call.get("flags") or [] if f.get("stage") == "turn_taking"}
        ordered = [turns[i] for i in sorted(turns)]
        for i, turn in enumerate(ordered):
            if turn["index"] in flagged or turn.get("ended_by") == "hangup":
                continue
            out += _auto(call, turn, ordered[i + 1] if i + 1 < len(ordered) else None)
    return out


def transcript_examples(call: Dict[str, Any]) -> List[Dict[str, Any]]:
    """ASR test cases from one call (no audio yet)."""
    if not on_recording_clock(call.get("turn_log") or {}):
        return []
    turns = _turns(call)
    out = []
    for label in call.get("labels") or []:
        turn = turns.get(label.get("turn"))
        if not turn or not turn.get("speech") or label.get("flag") not in TRANSCRIPT_FLAGS:
            continue
        heard = label.get("heard") or ""
        if label.get("answer") == "corrected":
            text, source = label.get("transcript") or "", "corrected"
        elif label.get("answer") == "dismissed" and label.get("flag") != "missed_speech" and heard:
            text, source = heard, "confirmed"  # the speech service had it right
        else:
            continue
        window = turn_window(turn)
        out.append(
            {
                "call_id": call["id"],
                "agent_id": call.get("agent_id"),
                "agent_version": call.get("agent_version"),
                "turn": turn["index"],
                "window": window,
                "file_window": window_to_file(window, _sync(call)),
                "text": text,
                "heard": heard,
                "source": source,
                "flag": label["flag"],
            }
        )
    return out


def _write(examples: Iterable[Dict[str, Any]], sink: Sink, row: Callable[[Dict[str, Any]], Dict[str, Any]], readme: str) -> Dict[str, Any]:
    lines, counts, skipped = [], {}, 0
    for ex in examples:
        path = recording_path(ex["call_id"])
        if path is None or not path.is_file():
            skipped += 1
            continue
        start, end = ex.get("file_window") or ex["window"]
        audio = read_clip(path, start, end, channel="caller", sample_rate=MODEL_RATE)
        if not len(audio):
            skipped += 1
            continue
        name = f"audio/{ex['call_id']}_t{ex['turn']}_{int(ex['window'][1] * 1000)}.flac"
        sink(name, encode(audio, MODEL_RATE, "FLAC"))
        lines.append(json.dumps({"file_name": name, **row(ex)}, ensure_ascii=False))
        counts[ex["source"]] = counts.get(ex["source"], 0) + 1
    sink("metadata.jsonl", ("\n".join(lines) + ("\n" if lines else "")).encode())
    sink("README.md", readme.encode())
    return {"examples": len(lines), "by_source": counts, "skipped_no_audio": skipped}


_SMART_TURN_README = """# Smart Turn examples from Conversa calls

Hugging Face audiofolder: `load_dataset("audiofolder", data_dir=".")`.

- audio: 16 kHz mono, the caller only, ending when Smart Turn decided
  (what the model heard: at most the last 8 s of the turn).
- endpoint_bool: true if the caller had finished speaking at that moment.
- source: `review` (a person's answer to a flagged turn) or `auto` (the call
  confirmed the model's verdict).
- language, call_id, agent_id, agent_version, turn, decision_at, flag.

The pipecat-ai/smart-turn training script reads `audio` and `endpoint_bool`.
"""

_ASR_README = """# ASR test cases from Conversa calls

Hugging Face audiofolder: `load_dataset("audiofolder", data_dir=".")`.

- audio: 16 kHz mono, the caller's turn.
- text: what the caller said (typed by a reviewer, or the transcript a
  reviewer confirmed right).
- heard: what the speech service transcribed during the call.
- source: `corrected` or `confirmed`; flag: the flag that led to the review.
"""


def write_smart_turn(examples: Iterable[Dict[str, Any]], sink: Sink) -> Dict[str, Any]:
    def row(ex: Dict[str, Any]) -> Dict[str, Any]:
        keep = ("endpoint_bool", "source", "call_id", "agent_id", "agent_version", "turn", "decision_at", "flag")
        return {"language": LANGUAGE, **{k: ex[k] for k in keep}}

    return _write(examples, sink, row, _SMART_TURN_README)


def write_asr(examples: Iterable[Dict[str, Any]], sink: Sink) -> Dict[str, Any]:
    def row(ex: Dict[str, Any]) -> Dict[str, Any]:
        return {k: ex[k] for k in ("text", "heard", "source", "call_id", "agent_id", "agent_version", "turn", "flag")}

    return _write(examples, sink, row, _ASR_README)


def dir_sink(root: Path) -> Sink:
    def add(name: str, data: bytes) -> None:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    return add


def summary(calls: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What an export would hold, without touching the audio."""
    reviewed = [ex for c in calls for ex in endpoint_examples(c)]
    asr = [ex for c in calls for ex in transcript_examples(c)]
    return {
        "smart_turn": {
            "review": len(reviewed),
            "complete": sum(ex["endpoint_bool"] for ex in reviewed),
            "incomplete": sum(not ex["endpoint_bool"] for ex in reviewed),
        },
        "asr": {"cases": len(asr), "corrected": sum(ex["source"] == "corrected" for ex in asr)},
    }
