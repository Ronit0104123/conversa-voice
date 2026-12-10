"""
Automatic flags: turns that probably went wrong, found from the turn log after
the call. No model and no API call: just timing and a few phrases, so it runs
on every call and can be re-run on old ones.

| flag              | stage        | what happened                                                       |
|-------------------|--------------|---------------------------------------------------------------------|
| cut_off           | turn_taking  | the turn ended, then the caller went on talking within 1.5 s        |
| late_end          | turn_taking  | Smart Turn kept saying "not done", the wait cap ended the turn, and |
|                   |              | the caller had in fact finished                                     |
| talked_over       | turn_taking  | the agent kept talking over the caller for a second or more         |
| slow_reply        | latency      | over 2 s from the end of the caller's speech to the agent's voice   |
| slow_tool         | latency      | a tool call took over 2.5 s                                         |
| missed_speech     | asr          | the caller spoke for a while and no transcript came back            |
| caller_correction | asr          | the caller corrected the agent ("maine kaha…", "I said…")           |
| agent_asked_again | asr          | the agent asked the caller to repeat themselves                     |
| asr_mismatch      | asr          | a second listen (Gemini, app/quality/second_pass.py) heard other    |
|                   |              | numbers or mostly other words than the live transcript              |

Turn-taking flags carry `model_label`: what Smart Turn should have said at
`decision_at`. A cut-off ended by the model means "incomplete" there; a late
end means "complete" at the first pause verdict. Those become training
labels once a person confirms them in the review queue.
"""
from __future__ import annotations

import re
import statistics
from typing import Any, Dict, List, Optional

# A caller who starts again this soon after their turn ended hadn't finished.
RESUME_WINDOW_SECS = 1.5
# …unless the agent had already been talking for a while (then it's a reply).
REPLY_GRACE_SECS = 1.0
SLOW_REPLY_SECS = 2.0
SLOW_TOOL_SECS = 2.5
OVERLAP_SECS = 1.0
MISSED_SPEECH_SECS = 0.8

# Hinglish as Saaras codemix writes it (Hindi in Devanagari, English in Latin
# script) and as typed or romanised text.
_CORRECTION = re.compile(
    r"(maine (kaha|bola)|मैंने (कहा|बोला)|i (said|told you)|that'?s (not|wrong)|not what i said|"
    r"\bgalat\b|\bghalat\b|ग़लत|गलत|\bwrong\b|aisa nahi|ऐसा नहीं|sahi nahi|सही नहीं)",
    re.I,
)
_ASK_AGAIN = re.compile(
    r"(dobara|दोबारा|phir se (bol|bata)|फिर से (बोल|बता)|repeat|say that again|didn'?t (catch|get) that|"
    r"samajh nahi|समझ नहीं|sunai nahi|सुनाई नहीं|could you (please )?say)",
    re.I,
)


def make_flag(kind: str, stage: str, turn: Dict[str, Any], span: List[float], detail: str, **extra: Any) -> Dict[str, Any]:
    return {"type": kind, "stage": stage, "turn": turn["index"], "span": [round(span[0], 2), round(span[1], 2)], "detail": detail, **extra}


def _speech_end(turn: Dict[str, Any]) -> Optional[float]:
    return turn["speech"][-1][1] if turn.get("speech") else None


def _overlap(a: List[float], b: List[Optional[float]]) -> float:
    end = b[1] if b[1] is not None else a[1]
    return max(0.0, min(a[1], end) - max(a[0], b[0]))


def _turn_taking(
    turn: Dict[str, Any], next_turn: Optional[Dict[str, Any]], agent_speech: List[List[float]], after_cut_off: bool
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    end, spoke = turn.get("end"), _speech_end(turn)
    if end is None or spoke is None or turn.get("ended_by") == "hangup":
        return out
    start = turn["speech"][0][0]
    preds = turn.get("predictions") or []
    resumed = next_turn["speech"][0][0] if next_turn and next_turn.get("speech") else None
    reply_start = (turn.get("reply") or [None])[0]
    cut = (
        resumed is not None
        and resumed - end <= RESUME_WINDOW_SECS
        and (reply_start is None or resumed <= reply_start + REPLY_GRACE_SECS)
    )
    if cut:
        last = preds[-1] if preds else None
        by_model = turn.get("ended_by") == "model" and last is not None
        detail = (
            f"Smart Turn said done (p {last['p']:.2f}) but the caller went on {resumed - end:.1f} s after the turn ended"
            if by_model
            else f"The {turn.get('ended_by', 'turn').replace('_', ' ')} ended the turn and the caller went on {resumed - end:.1f} s later"
        )
        out.append(
            make_flag(
                "cut_off", "turn_taking", turn, [start, min(next_turn["speech"][-1][1], start + 60)], detail,
                ended_by=turn.get("ended_by"),
                model_label="incomplete" if by_model else None,
                decision_at=last["at"] if by_model else None,
            )
        )
    elif turn.get("ended_by") == "wait_cap" and preds:
        first_pause = next((p for p in preds if p["at"] >= spoke), preds[-1])
        out.append(
            make_flag(
                "late_end", "turn_taking", turn, [start, end + 0.5],
                f"Smart Turn said not done (p {first_pause['p']:.2f}); the turn ended only when the wait cap ran out, {end - spoke:.1f} s after the caller stopped",
                model_label="complete",
                decision_at=first_pause["at"],
            )
        )

    # After a cut-off the agent answers over the rest of the sentence: that
    # overlap is the cut-off's doing, already flagged once.
    talk = sum(_overlap(run, seg) for run in turn["speech"] for seg in agent_speech)
    if talk >= OVERLAP_SECS and not turn.get("barge_in") and not after_cut_off:
        out.append(make_flag("talked_over", "turn_taking", turn, [start, spoke], f"The agent talked over the caller for {talk:.1f} s"))
    return out


def _latency(turn: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    spoke = _speech_end(turn)
    reply = turn.get("reply")
    if spoke is not None and reply:
        wait = reply[0] - spoke
        if wait > SLOW_REPLY_SECS:
            out.append(make_flag("slow_reply", "latency", turn, [spoke - 1.0, reply[0] + 1.0], f"{wait:.1f} s of silence before the agent answered"))
    for tool in turn.get("tools") or []:
        if tool.get("end") is not None and tool["end"] - tool["start"] > SLOW_TOOL_SECS:
            out.append(
                make_flag("slow_tool", "latency", turn, [tool["start"], tool["end"]], f"{tool['name']} took {tool['end'] - tool['start']:.1f} s", tool=tool["name"])
            )
    return out


def _asr(turn: Dict[str, Any], prev_turn: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    speech = turn.get("speech") or []
    spoken = sum(b - a for a, b in speech)
    text = (turn.get("text") or "").strip()
    if spoken >= MISSED_SPEECH_SECS and not text and turn.get("ended_by") != "hangup":
        out.append(make_flag("missed_speech", "asr", turn, [speech[0][0], speech[-1][1]], f"{spoken:.1f} s of speech and no transcript"))
    if text and _CORRECTION.search(text) and prev_turn is not None:
        out.append(
            make_flag(
                "caller_correction", "asr", prev_turn, _span(prev_turn, turn),
                f'The caller corrected the agent next turn: "{text[:80]}"', heard=prev_turn.get("text", ""),
            )
        )
    reply_text = turn.get("reply_text") or ""
    if reply_text and _ASK_AGAIN.search(reply_text) and speech:
        out.append(
            make_flag("agent_asked_again", "asr", turn, [speech[0][0], speech[-1][1]], f'The agent asked to hear it again: "{reply_text[:80]}"', heard=text)
        )
    return out


def _span(turn: Dict[str, Any], until: Dict[str, Any]) -> List[float]:
    start = turn["speech"][0][0] if turn.get("speech") else (turn.get("end") or 0.0)
    end = _speech_end(until) or turn.get("end") or start
    return [start, min(end, start + 60)]


def flag_call(turn_log: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every flag for one call, in turn order."""
    turns = [t for t in (turn_log or {}).get("turns") or [] if "index" in t]
    agent = (turn_log or {}).get("agent_speech") or []
    flags: List[Dict[str, Any]] = []
    cut = False
    for i, turn in enumerate(turns):
        nxt = turns[i + 1] if i + 1 < len(turns) else None
        prev = turns[i - 1] if i > 0 else None
        found = _turn_taking(turn, nxt, agent, after_cut_off=cut)
        cut = any(f["type"] == "cut_off" for f in found)
        flags += found + _latency(turn) + _asr(turn, prev)
    return sorted(flags, key=lambda f: (f["turn"], f["type"]))


def summarize(turn_log: Dict[str, Any], flags: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per-call numbers the agent's quality page adds up across calls."""
    turns = [t for t in (turn_log or {}).get("turns") or [] if t.get("ended_by") != "hangup"]
    end_waits = [t["end"] - _speech_end(t) for t in turns if t.get("end") is not None and _speech_end(t) is not None]
    replies = [t["reply"][0] - _speech_end(t) for t in turns if t.get("reply") and _speech_end(t) is not None]
    counts: Dict[str, int] = {}
    for f in flags:
        counts[f["type"]] = counts.get(f["type"], 0) + 1
    return {
        "turns": len(turns),
        "flags": counts,
        "end_wait_ms": [round(w * 1000) for w in end_waits],
        "reply_ms": [round(r * 1000) for r in replies],
        "p50_end_wait_ms": round(statistics.median(end_waits) * 1000) if end_waits else None,
        "p50_reply_ms": round(statistics.median(replies) * 1000) if replies else None,
    }
