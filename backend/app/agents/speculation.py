"""
Start the reply while Deepgram is still finalizing the caller's last words.

At each VAD stop Pipecat asks Deepgram to finalize and Smart Turn judges the
pause. The LLM only started once both were in: the finalized transcript a
round trip later (0.2-0.3 s from our servers), or Smart Turn's wait when it
was unsure (up to `smart_turn_max_wait_secs`). Here the LLM starts at the VAD
stop on what has been heard so far (earlier finals plus the latest interim),
and again when a final transcript adds words while the caller is silent.
Pipecat's speculation gate holds that reply inside the LLM service, so
nothing reaches the TTS or the context until the turn really ends:

  - the turn ends and the committed transcript says the same words: the held
    reply is released, and the context gets the committed transcript;
  - the words differ: the held reply is dropped and the LLM answers the
    committed transcript, as before;
  - the caller speaks again: the reply is withdrawn and generation stops.

A speculative reply that reaches a tool call is withdrawn by Pipecat before
the tool runs, so tools only ever see committed turns. `veto` keeps turns that
other processors answer themselves (the order guard's fixed replies) on the
ordinary path.

Deepgram's empty reply to a finalize (TranscriptCompleteFrame) counts as the
finalized transcript, so such turns don't wait for the fallback timeout.

The speculation can start before the VAD stop too, at a shorter pause
(app/agents/early_pause.py): `early_pause` and `resumed`.

Smart Turn calls many complete Hindi sentences unfinished ("मैं इसे cancel
करना चाहता हूं।" at p=0.07), so about 45% of turns waited out
`smart_turn_max_wait_secs`. When Deepgram's final transcript ends a sentence
(".", "?", "!", "।"), the turn ends after FINISHED_SENTENCE_WAIT_SECS of
silence instead. A fragment ("B दो सौ चार", "वाकड़, पुणे,") still gets the
full wait, so a caller dictating an address can pause between the parts.
"""
from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from typing import Callable, List, Optional

from loguru import logger
from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
from pipecat.frames.frames import (
    EagerEndOfTurnCancelFrame,
    Frame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.turns.types import ProcessFrameResult, UserTurnSpeculation
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy

from app.agent.deepgram_stt import TranscriptCompleteFrame

FINISHED_SENTENCE_WAIT_SECS = 0.8  # of silence, from the end of speech
_SENTENCE_END = re.compile(r"[.?!।॥]\s*$")

Veto = Callable[[str], bool]
OnSettled = Callable[[str], None]


def spoken_words(text: str) -> List[str]:
    """Words without case or punctuation. Unlike Pipecat's NormalizedMatch this
    keeps combining marks: "है" and "हैं" are different words."""
    text = unicodedata.normalize("NFKC", text).casefold()
    kept = "".join(" " if unicodedata.category(ch)[0] in "PSZ" else ch for ch in text)
    return kept.split()


def same_words(a: str, b: str) -> bool:
    return spoken_words(a) == spoken_words(b)


def ends_sentence(text: str) -> bool:
    return bool(spoken_words(text)) and bool(_SENTENCE_END.search(text))


class SpeculativeSmartTurnStopStrategy(TurnAnalyzerUserTurnStopStrategy):
    """Smart Turn ending, with the reply speculated from each VAD stop."""

    def __init__(self, *, veto: Optional[Veto] = None, on_settled: Optional[OnSettled] = None, **kwargs):
        """`on_settled` hears how each speculation ended: kept | redone | withdrawn."""
        super().__init__(**kwargs)
        self._veto = veto
        self._on_settled = on_settled
        self._finals: List[str] = []
        self._interim = ""
        self._speculation: Optional[UserTurnSpeculation] = None
        self._pause = 0  # VAD pauses seen; a verdict counts only for the latest
        self._judging: Optional[asyncio.Task] = None
        self._finishing: Optional[asyncio.Task] = None
        self._early_paused = False  # quiet for a moment, before the VAD stop
        # Smart Turn itself called the caller's latest pause the end of their turn
        # (not the finished-sentence rule or the wait cap).
        self.smart_turn_sure = False
        self.last_turn_text = ""  # the committed transcript of the turn that last ended

    def _heard(self) -> str:
        return " ".join(t.strip() for t in [*self._finals, self._interim] if t.strip())

    def _committed(self) -> str:
        """What the context gets for this turn: final transcripts only."""
        return " ".join(t.strip() for t in self._finals if t.strip())

    def _settled(self, how: str) -> None:
        if self._on_settled is not None:
            self._on_settled(how)

    # ── Smart Turn off the frame path ────────────────────────────────────────
    # Pipecat awaits the verdict (0.2-0.3 s of CPU on our servers) while
    # handling the VAD stop, so the finalized transcript waited behind it and
    # could only end the turn, never start the reply early. Judged in a task,
    # the transcript re-speculates at once and the reply is under way when
    # the verdict lands. A verdict for a pause the caller has since broken
    # (VAD start, turn boundary) is ignored.
    async def _handle_vad_user_stopped_speaking(self, frame: VADUserStoppedSpeakingFrame):
        self._vad_user_speaking = False
        self._stop_secs = frame.stop_secs
        self._vad_stopped = True
        self._early_paused = False
        speech_end = frame.timestamp - frame.stop_secs
        deadline = speech_end + self._stt_timeout  # as Pipecat's
        self._pause += 1
        self._judging = self.task_manager.create_task(self._judge(self._pause, deadline, speech_end), f"{self}::judge")

    async def _judge(self, pause: int, deadline: float, speech_end: float) -> None:
        try:
            # Run the ASR deadline alongside the acoustic model. With a busy
            # CPU a final, complete order phrase can be ready before the
            # verdict. The usual turn-complete and transcript gates still apply.
            if pause != self._pause:
                return
            if self._timeout_task:
                await self.task_manager.cancel_task(self._timeout_task)
            self._timeout_task = self.task_manager.create_task(
                self._timeout_handler(max(0.0, deadline - time.time())), f"{self}::_timeout_handler"
            )
            state, prediction = await self._turn_analyzer.analyze_end_of_turn()
            await self._handle_prediction_result(prediction)
            if pause != self._pause:
                return
            self._turn_complete = state == EndOfTurnState.COMPLETE
            self.smart_turn_sure = self._turn_complete
            if not self._turn_complete and FINISHED_SENTENCE_WAIT_SECS < self._turn_analyzer.params.stop_secs:
                if self._finishing is not None:
                    await self.task_manager.cancel_task(self._finishing)
                self._finishing = self.task_manager.create_task(
                    self._finish_sentence(pause, speech_end + FINISHED_SENTENCE_WAIT_SECS), f"{self}::finish"
                )
            await self._maybe_trigger_user_turn_stopped()
        finally:
            if pause == self._pause:
                self._judging = None

    async def _finish_sentence(self, pause: int, at: float) -> None:
        """End the turn at `at` if the caller is still quiet and their last
        words make a sentence; otherwise Smart Turn's wait stands."""
        try:
            await asyncio.sleep(max(0.0, at - time.time()))
        finally:
            if pause == self._pause:
                self._finishing = None
        if pause != self._pause or self._vad_user_speaking or self._turn_complete:
            return
        if ends_sentence(self._committed()):
            logger.debug(f"{self}: a finished sentence ends the turn: [{self._committed()}]")
            self._turn_complete = True
            await self._maybe_trigger_user_turn_stopped()

    async def _discard_pending_end_of_turn(self):
        self._pause += 1  # any verdict still running is for a pause that's over
        await super()._discard_pending_end_of_turn()

    async def cleanup(self):
        for task in (self._judging, self._finishing):
            if task is not None:
                await self.task_manager.cancel_task(task)
        self._judging = self._finishing = None
        await super().cleanup()

    # ── Speculation ──────────────────────────────────────────────────────────
    def _paused(self) -> bool:
        return (self._vad_stopped and not self._vad_user_speaking) or self._early_paused

    async def early_pause(self) -> None:
        """The caller has been quiet a moment; the VAD stop may follow."""
        if self._vad_user_speaking:
            self._early_paused = True
            await self._speculate()

    async def resumed(self) -> None:
        """The caller went on before the VAD stop."""
        if self._early_paused:
            self._early_paused = False
            # A finalize sent at the pause may have marked a transcript final:
            # it doesn't cover what they're saying now.
            self._transcript_finalized = False
            await self._withdraw()

    async def process_frame(self, frame: Frame) -> ProcessFrameResult:
        # Before the base class, which can end the turn on this very frame.
        if isinstance(frame, TranscriptionFrame):
            if frame.text.strip():
                self._finals.append(frame.text)
            self._interim = ""
            # Deepgram interims come about once a second, so the speculation
            # from the VAD stop often misses the last words. Redo it when they
            # arrive, unless this transcript ends the turn anyway.
            if self._paused() and not (frame.finalized and self._turn_complete):
                await self._speculate()
        elif isinstance(frame, TranscriptCompleteFrame):
            if self._vad_stopped and not self._vad_user_speaking:
                self._transcript_finalized = True
                await self._maybe_trigger_user_turn_stopped()
        elif isinstance(frame, InterimTranscriptionFrame):
            self._interim = frame.text
        elif isinstance(frame, EagerEndOfTurnCancelFrame):
            self.withdrawn_downstream()
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self._early_paused = False
            self.smart_turn_sure = False
            await self._withdraw()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            await self._speculate()
        return await super().process_frame(frame)

    def withdrawn_downstream(self) -> None:
        """The LLM dropped the held reply (it wanted a tool call).

        Also called by the LLM directly: a call where the caller cut into a
        tool's hold line lost this notice on the frame path, and the turn then
        ended as "kept" with nothing held, so the agent never answered.
        """
        if self._speculation is not None:
            logger.debug(f"{self}: speculation withdrawn by the LLM")
            self._speculation = None
            self._settled("withdrawn")

    async def _speculate(self) -> None:
        text = self._heard()
        if self._speculation is not None:
            if same_words(self._speculation.text, text):
                return
            await self._withdraw()
        if not text or (self._veto is not None and self._veto(text)):
            return
        self._speculation = UserTurnSpeculation(text=text)
        await self.trigger_user_turn_inference_triggered(speculation=self._speculation)

    async def _withdraw(self) -> None:
        if self._speculation is not None:
            self._speculation = None
            self._settled("withdrawn")
            await self.trigger_user_turn_speculation_cancelled()

    async def trigger_user_turn_stopped(self, *, enable_user_speaking_frames: Optional[bool] = None):
        speculation, self._speculation = self._speculation, None
        committed = self._committed()
        self.last_turn_text = committed
        # Punctuation and order state can change how the final turn is handled
        # even when its spoken words match the interim transcript.
        if (speculation is not None and same_words(speculation.text, committed)
                and ("?" in speculation.text) == ("?" in committed)
                and not (self._veto and self._veto(committed))):
            self._settled("kept")
            # The reply is on its way: only write the turn to the context.
            await self.trigger_user_turn_finalized(
                enable_user_speaking_frames=enable_user_speaking_frames, confirms_speculation=True
            )
            return
        if speculation is not None:
            logger.debug(f"{self}: speculation redone (speculated: [{speculation.text}], committed: [{self._committed()}])")
            self._settled("redone")
            await self.trigger_user_turn_speculation_cancelled()
        await super().trigger_user_turn_stopped(enable_user_speaking_frames=enable_user_speaking_frames)

    async def _reset(self):
        # Both turn boundaries. A speculation still open here (an interruption,
        # the stop watchdog) would otherwise stay held until superseded.
        await self._withdraw()
        self._finals = []
        self._interim = ""
        await super()._reset()
