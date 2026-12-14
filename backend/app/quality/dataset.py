"""
An ASR test set from reviewed calls, cut from the recordings on demand.

One test case per reviewed transcript flag: the caller's audio for the
turn, what the speech service heard, and what was said (corrected, or
confirmed right). Written as a Hugging Face `audiofolder` dataset:
`audio/*.flac` plus `metadata.jsonl`
(`load_dataset("audiofolder", data_dir=...)`).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from app.quality.labels import TRANSCRIPT_FLAGS
from app.quality.turn_log import on_recording_clock
from app.recording.clips import MODEL_RATE, encode, read_clip
from app.recording.store import recording_path
from app.recording.sync import window_to_file

TURN_PAD_SECS = 0.3

Sink = Callable[[str, bytes], None]


def _turns(call: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    return {t["index"]: t for t in (call.get("turn_log") or {}).get("turns") or [] if "index" in t}


def turn_window(turn: Dict[str, Any]) -> List[float]:
    """The caller's whole turn, padded a little (at most a minute): what its
    transcript was made from."""
    start, end = turn["speech"][0][0] - TURN_PAD_SECS, turn["speech"][-1][1] + TURN_PAD_SECS
    return [round(max(0.0, start), 3), round(min(end, start + 60), 3)]


def _sync(call: Dict[str, Any]) -> Optional[List[List[float]]]:
    return (call.get("recording") or {}).get("sync")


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


_ASR_README = """# ASR test cases from Conversa calls

Hugging Face audiofolder: `load_dataset("audiofolder", data_dir=".")`.

- audio: 16 kHz mono, the caller's turn.
- text: what the caller said (typed by a reviewer, or the transcript a
  reviewer confirmed right).
- heard: what the speech service transcribed during the call.
- source: `corrected` or `confirmed`; flag: the flag that led to the review.
"""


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
    asr = [ex for c in calls for ex in transcript_examples(c)]
    return {"asr": {"cases": len(asr), "corrected": sum(ex["source"] == "corrected" for ex in asr)}}
