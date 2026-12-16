"""
The turn log: when the caller and the agent spoke, and how each caller turn
was ended.

An observer on the call's pipeline watches the frames that mark speech and
turn-taking, and writes one row per caller turn:

    {"index": 0,
     "speech": [[2.10, 3.05], [3.60, 5.42]],   # caller's speech runs (VAD)
     "predictions": [                          # Smart Turn, at each pause
         {"at": 3.25, "complete": false, "p": 0.18, "heard_until": 3.20},
         {"at": 5.62, "complete": true,  "p": 0.91, "heard_until": 5.57}],
     "end": 5.64,                              # when the turn was ended
     "ended_by": "model",                      # model | wait_cap | silence
     "text": "haan ji, address wahi hai",      # final transcript
     "reply": [6.31, 9.80],                    # the agent's answer
     "reply_text": "Theek hai, ...",           # what it said (as spoken)
     "barge_in": false,                        # started over the agent
     "tools": [{"name": "update_order", "start": 6.0, "end": 6.4}]}

plus the agent's speech runs for the whole call. Every time is seconds on the
call's clock, which starts at the caller's first audio (app/recording/sync.py
maps it onto the recording, so each turn can be cut out of the file).

VAD reports a start `start_secs` after speech began and a stop `stop_secs`
after it ended; both are moved back to when the speech really happened.
Each prediction keeps `heard_until`, the end of the audio the model judged:
the arrival of the last chunk in its buffer (app/agents/smart_turn.py), or
the VAD stop when that isn't known. `at` is a little later, when the verdict
came out.

A recorded call's log says `"clock": "recording"`: its times are positions in
the audio file, which is what datasets cut by.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSTextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import TurnMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed

from app.core.call_record import CallRecord


def heard_until(turn: Dict[str, Any], at: float) -> float:
    """The end of the audio Smart Turn judged for its verdict at `at` (falls
    back to `at` for logs written before `heard_until` was kept)."""
    pred = min(turn.get("predictions") or [], key=lambda p: abs(p["at"] - at), default=None)
    if pred is not None and abs(pred["at"] - at) < 0.05 and pred.get("heard_until") is not None:
        return pred["heard_until"]
    return at


def on_recording_clock(turn_log: Dict[str, Any]) -> bool:
    """Times in this log are positions in the call's recording."""
    return (turn_log or {}).get("clock") == "recording"


def _r(t: float) -> float:
    return round(max(t, 0.0), 3)


class TurnLog:
    """Builds the rows from timing events; the observer below feeds it."""

    def __init__(self, end_of_turn: str = "smart_turn") -> None:
        self.end_of_turn = end_of_turn  # how turns end on this call: smart_turn | silence
        self.turns: List[Dict[str, Any]] = []
        self.agent_speech: List[List[float]] = []
        self._open: Optional[Dict[str, Any]] = None  # the caller turn in progress
        self._speech_start: Optional[float] = None
        self._heard_until: Optional[float] = None  # the last VAD stop, as it happened
        self._agent_start: Optional[float] = None
        self._awaiting_reply: Optional[Dict[str, Any]] = None  # ended turn the agent hasn't answered yet
        self._tools: Dict[str, Dict[str, Any]] = {}

    # ── caller ────────────────────────────────────────────────────────────────
    def _turn(self) -> Dict[str, Any]:
        if self._open is None:
            self._open = {"speech": [], "predictions": [], "barge_in": self._agent_start is not None}
        return self._open

    def caller_started(self, t: float) -> None:
        if self._speech_start is None:
            self._speech_start = t
            self._turn()

    def caller_stopped(self, t: float, heard_until: Optional[float] = None) -> None:
        if heard_until is not None:
            self._heard_until = heard_until
        if self._speech_start is None:
            return
        self._turn()["speech"].append([_r(self._speech_start), _r(max(t, self._speech_start))])
        self._speech_start = None

    def prediction(self, t: float, complete: bool, probability: float, heard_until: Optional[float] = None) -> None:
        row = {"at": _r(t), "complete": bool(complete), "p": round(float(probability), 3)}
        heard = heard_until if heard_until is not None else self._heard_until
        if heard is not None:
            row["heard_until"] = _r(heard)
        self._turn()["predictions"].append(row)

    def transcript(self, text: str) -> None:
        turn = self._open or self._awaiting_reply
        if turn is not None and text.strip():
            turn["text"] = f"{turn.get('text', '')} {text.strip()}".strip()

    def turn_ended(self, t: float) -> None:
        turn = self._open
        if turn is None:
            return
        if self._speech_start is not None:  # ended while VAD still heard speech (e.g. a forced stop)
            self.caller_stopped(t)
        turn["end"] = _r(t)
        turn["ended_by"] = self._ended_by(turn)
        turn["index"] = len(self.turns)
        turn.setdefault("text", "")
        self.turns.append(turn)
        self._open = None
        self._awaiting_reply = turn

    def _ended_by(self, turn: Dict[str, Any]) -> str:
        if self.end_of_turn == "silence":
            return "silence"
        last = turn["predictions"][-1] if turn["predictions"] else None
        # The model ends a turn with a "complete" verdict; otherwise the wait
        # cap (smart_turn_max_wait_secs) ran out while it said "incomplete".
        return "model" if last and last["complete"] else "wait_cap"

    # ── agent ─────────────────────────────────────────────────────────────────
    def agent_text(self, text: str) -> None:
        """Text the agent speaks in answer to the last caller turn."""
        turn = self._awaiting_reply
        if turn is not None and text.strip():
            turn["reply_text"] = " ".join(f"{turn.get('reply_text', '')} {text.strip()}".split())

    def agent_started(self, t: float) -> None:
        if self._agent_start is not None:
            return
        self._agent_start = t
        if self._awaiting_reply is not None and "reply" not in self._awaiting_reply:
            self._awaiting_reply["reply"] = [_r(t), None]

    def agent_stopped(self, t: float) -> None:
        if self._agent_start is None:
            return
        self.agent_speech.append([_r(self._agent_start), _r(t)])
        reply = (self._awaiting_reply or {}).get("reply")
        if reply is not None and reply[1] is None:
            reply[1] = _r(t)
            self._awaiting_reply = None
        self._agent_start = None

    def tool_started(self, call_id: str, name: str, t: float) -> None:
        # Upstream and downstream copies can have different frame ids.
        if call_id in self._tools:
            return
        row = {"name": name, "start": _r(t), "end": None}
        self._tools[call_id] = row
        target = self._awaiting_reply or (self.turns[-1] if self.turns else None)
        if target is not None:
            target.setdefault("tools", []).append(row)

    def tool_finished(self, call_id: str, t: float) -> None:
        row = self._tools.pop(call_id, None)
        if row is not None:
            row["end"] = _r(t)

    # ── end of call ───────────────────────────────────────────────────────────
    def close(self, t: float) -> None:
        """Close whatever is still open when the call ends."""
        if self._speech_start is not None:
            self.caller_stopped(t)
        if self._agent_start is not None:
            self.agent_stopped(t)
        if self._open is not None and self._open["speech"]:
            self._open["end"] = None  # the caller was still mid-turn at hang-up
            self._open["ended_by"] = "hangup"
            self._open["index"] = len(self.turns)
            self._open.setdefault("text", "")
            self.turns.append(self._open)
        self._open = None

    def snapshot(self) -> Dict[str, Any]:
        return {"turns": [dict(t) for t in self.turns], "agent_speech": [list(s) for s in self.agent_speech]}


_TIMED = (
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSTextFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
)


class TurnLogObserver(BaseObserver):
    """Feeds a TurnLog from the pipeline's frames, timed on the call's clock.

    Frames are seen once per hop, and some are sent both up and downstream,
    so each frame id is handled once and TurnLog ignores repeated starts/stops.

    The clock starts at the caller's first audio (AudioClock), which comes
    after the speech services connect; on a recorded call nothing is logged
    before then, so every time maps onto the file. Without a recorder the
    first logged event starts the clock if the audio hasn't.
    """

    def __init__(
        self,
        record: CallRecord,
        end_of_turn: str = "smart_turn",
        *,
        recorded: bool = False,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        super().__init__()
        self.log = TurnLog(end_of_turn)
        self._record = record
        self._recorded = recorded
        self._clock = clock or record.elapsed
        self._seen: set[int] = set()

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if not isinstance(frame, _TIMED) or frame.id in self._seen:
            return
        if self._recorded and not self._record.clock_started:
            return  # before the recording's first sample
        handled = True
        now = self._clock()
        log = self.log
        if isinstance(frame, VADUserStartedSpeakingFrame):
            log.caller_started(now - frame.start_secs)
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            log.caller_stopped(now - frame.stop_secs, heard_until=now)
        elif isinstance(frame, UserStoppedSpeakingFrame):
            log.turn_ended(now)
        elif isinstance(frame, MetricsFrame):
            turn = [d for d in frame.data if isinstance(d, TurnMetricsData)]
            judged = self._record.judged_until
            heard = self._record.clock_of(judged) if judged is not None else None
            for d in turn:
                log.prediction(now, d.is_complete, d.probability, heard_until=heard)
            handled = bool(turn)
        elif isinstance(frame, TranscriptionFrame):
            log.transcript(frame.text)
        elif isinstance(frame, TTSTextFrame):
            log.agent_text(frame.text)
        elif isinstance(frame, BotStartedSpeakingFrame):
            log.agent_started(now)
        elif isinstance(frame, BotStoppedSpeakingFrame):
            log.agent_stopped(now)
        elif isinstance(frame, FunctionCallInProgressFrame):
            log.tool_started(frame.tool_call_id, frame.function_name, now)
        elif isinstance(frame, FunctionCallResultFrame):
            log.tool_finished(frame.tool_call_id, now)
        else:  # UserStartedSpeakingFrame: the turn already opened at the first VAD start
            handled = False
        if handled:
            self._seen.add(frame.id)
            self._save()

    def _save(self) -> None:
        snapshot = self.log.snapshot()
        if self._recorded:
            snapshot["clock"] = "recording"
        self._record.turn_log = snapshot

    def close(self) -> None:
        if self._recorded and not self._record.clock_started:
            return
        self.log.close(self._clock())
        self._save()
