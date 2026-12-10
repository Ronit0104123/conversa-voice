"""
Labels: a person's answer to a flag, after listening to the turn.

Flags are guesses from timing and phrases; a label is the checked answer,
and labels are what the datasets are built from.

| flags                                            | question                         | answers                          |
|--------------------------------------------------|----------------------------------|----------------------------------|
| cut_off, late_end                                | had the caller finished?         | complete, incomplete, unsure     |
| missed_speech, caller_correction, agent_asked_again, asr_mismatch | what did the caller say? | corrected (+ transcript), dismissed |
| talked_over                                      | was it a real problem?           | confirmed, dismissed             |

`complete` / `incomplete` become Smart Turn training examples: the caller's
audio up to `decision_at`, the moment the model decided. A correction
becomes an ASR test case: the turn's audio and what was really said.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.quality.turn_log import heard_until

ENDPOINT_FLAGS = frozenset({"cut_off", "late_end"})
TRANSCRIPT_FLAGS = frozenset({"missed_speech", "caller_correction", "agent_asked_again", "asr_mismatch"})
REVIEWABLE = ENDPOINT_FLAGS | TRANSCRIPT_FLAGS | {"talked_over"}

ANSWERS: Dict[str, frozenset] = {
    **{f: frozenset({"complete", "incomplete", "unsure"}) for f in ENDPOINT_FLAGS},
    **{f: frozenset({"corrected", "dismissed"}) for f in TRANSCRIPT_FLAGS},
    "talked_over": frozenset({"confirmed", "dismissed"}),
}

MAX_TRANSCRIPT_CHARS = 500


class LabelError(ValueError):
    pass


def _turn(turn_log: Dict[str, Any], index: int) -> Optional[Dict[str, Any]]:
    return next((t for t in (turn_log or {}).get("turns") or [] if t.get("index") == index), None)


def decision_time(flag: Dict[str, Any], turn: Optional[Dict[str, Any]]) -> Optional[float]:
    """When the turn was decided: the model's verdict if there was one, else
    the last verdict, else the turn's end (silence timer, no model)."""
    if flag.get("decision_at") is not None:
        return flag["decision_at"]
    preds = (turn or {}).get("predictions") or []
    if preds:
        return preds[-1]["at"]
    return (turn or {}).get("end")


def _heard(flag: Dict[str, Any], turn: Dict[str, Any]) -> Optional[float]:
    at = decision_time(flag, turn)
    return heard_until(turn, at) if at is not None else None


def make_label(call: Dict[str, Any], turn: int, flag_type: str, answer: str, transcript: Optional[str] = None) -> Dict[str, Any]:
    """Validate one answer against the call's flags and build the stored label."""
    flag = next((f for f in call.get("flags") or [] if f.get("turn") == turn and f.get("type") == flag_type), None)
    if flag is None:
        raise LabelError(f"Turn {turn} has no {flag_type} flag")
    if flag_type not in REVIEWABLE:
        raise LabelError(f"{flag_type} flags aren't reviewed")
    if answer not in ANSWERS[flag_type]:
        raise LabelError(f"{flag_type} takes one of: {', '.join(sorted(ANSWERS[flag_type]))}")

    row = _turn(call.get("turn_log") or {}, turn)
    label: Dict[str, Any] = {
        "turn": turn,
        "flag": flag_type,
        "answer": answer,
        "span": flag.get("span"),
        "labelled_at": datetime.now(timezone.utc).isoformat(),
    }
    if flag_type in ENDPOINT_FLAGS:
        label["decision_at"] = decision_time(flag, row)
    if flag_type in TRANSCRIPT_FLAGS:
        # caller_correction is flagged on the turn that was misheard; its text
        # is what the speech service heard there.
        label["heard"] = flag.get("heard", (row or {}).get("text", ""))
        if answer == "corrected":
            text = (transcript or "").strip()
            if not text:
                raise LabelError("Type what the caller said")
            label["transcript"] = text[:MAX_TRANSCRIPT_CHARS]
    return label


def upsert(labels: List[Dict[str, Any]], label: Dict[str, Any]) -> List[Dict[str, Any]]:
    """One label per (turn, flag): a new answer replaces the old one."""
    rest = [x for x in labels or [] if (x.get("turn"), x.get("flag")) != (label["turn"], label["flag"])]
    return sorted([*rest, label], key=lambda x: (x["turn"], x["flag"]))


def remove(labels: List[Dict[str, Any]], turn: int, flag_type: str) -> List[Dict[str, Any]]:
    return [x for x in labels or [] if (x.get("turn"), x.get("flag")) != (turn, flag_type)]


def pending(call: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The call's reviewable flags that nobody has answered yet."""
    done = {(x.get("turn"), x.get("flag")) for x in call.get("labels") or []}
    turns = {t.get("index"): t for t in (call.get("turn_log") or {}).get("turns") or []}
    out = []
    for flag in call.get("flags") or []:
        if flag.get("type") not in REVIEWABLE or (flag.get("turn"), flag.get("type")) in done:
            continue
        turn = turns.get(flag.get("turn")) or {}
        out.append(
            {
                "call_id": call.get("id") or call.get("_id"),
                "agent_id": call.get("agent_id"),
                "agent_version": call.get("agent_version"),
                "started_at": call.get("started_at"),
                "flag": flag,
                "text": turn.get("text", ""),
                "reply_text": turn.get("reply_text", ""),
                "speech_start": (turn.get("speech") or [[None]])[0][0],
                "decision_at": decision_time(flag, turn) if flag["type"] in ENDPOINT_FLAGS else None,
                "heard_until": _heard(flag, turn) if flag["type"] in ENDPOINT_FLAGS else None,
                "answers": sorted(ANSWERS[flag["type"]]),
            }
        )
    return out


def tally(calls: List[Dict[str, Any]]) -> Dict[str, int]:
    """Answers given so far, e.g. {"incomplete": 12, "corrected": 3}."""
    counts: Dict[str, int] = {}
    for call in calls:
        for label in call.get("labels") or []:
            counts[label["answer"]] = counts.get(label["answer"], 0) + 1
    return counts
