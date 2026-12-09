"""
The turn log: when the caller and the agent spoke, and how each caller turn
was ended.

An observer on the call's pipeline watches the frames that mark speech and
turn-taking, and writes one row per caller turn:

    {"index": 0,
     "speech": [[2.10, 3.05], [3.60, 5.42]],   # caller's speech runs (VAD)
     "predictions": [                          # Smart Turn, at each pause
         {"at": 3.25, "complete": false, "p": 0.18},
         {"at": 5.62, "complete": true,  "p": 0.91}],
     "end": 5.64,                              # when the turn was ended
     "ended_by": "model",                      # model | wait_cap | silence
     "text": "haan ji, address wahi hai",      # final transcript
     "reply": [6.31, 9.80],                    # the agent's answer
     "reply_text": "Theek hai, ...",           # what it said (as spoken)
     "barge_in": false,                        # started over the agent
     "tools": [{"name": "update_order", "start": 6.0, "end": 6.4}]}

plus the agent's speech runs for the whole call. Every time is seconds on the
call's clock, which the recorder starts at the first sample of the audio file
(CallRecord.mark_clock), so each turn can be cut out of the recording.

VAD reports a start `start_secs` after speech began and a stop `stop_secs`
after it ended; both are moved back to when the speech really happened.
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

    def caller_stopped(self, t: float) -> None:
        if self._speech_start is None:
            return
        self._turn()["speech"].append([_r(self._speech_start), _r(max(t, self._speech_start))])
        self._speech_start = None

    def prediction(self, t: float, complete: bool, probability: float) -> None:
        self._turn()["predictions"].append({"at": _r(t), "complete": bool(complete), "p": round(float(probability), 3)})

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

    On a recorded call the recorder starts the clock at the file's first
    sample, which comes after the speech services connect; nothing is logged
    before then, so times stay positions in the file. Without a recorder the
    first logged event starts the clock.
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
            log.caller_stopped(now - frame.stop_secs)
        elif isinstance(frame, UserStoppedSpeakingFrame):
            log.turn_ended(now)
        elif isinstance(frame, MetricsFrame):
            turn = [d for d in frame.data if isinstance(d, TurnMetricsData)]
            for d in turn:
                log.prediction(now, d.is_complete, d.probability)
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
            self._record.turn_log = log.snapshot()

    def close(self) -> None:
        if self._recorded and not self._record.clock_started:
            return
        self.log.close(self._clock())
        self._record.turn_log = self.log.snapshot()
