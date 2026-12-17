"""
Start the reply while Deepgram is still finalizing the caller's words.

Smart Turn already knows the caller has paused. The transcript that matters is
usually sitting in the latest interim result; the finalized one is the same
words after a round trip. Waiting for that round trip, and for the safety-net
timer behind it, is silence the caller hears.

On a pause we run the model against the interim text and hold everything it
says. When the finalized transcript matches, the held audio is released and
the model is not called again. If the caller resumes, or the final text
differs, the held reply is dropped and the turn proceeds as it does today.
A tool call is never kept from this early pass: tools run only on the
committed transcript.
"""
from __future__ import annotations

import asyncio
from typing import Optional

import structlog
from pipecat.frames.frames import EagerEndOfTurnCancelFrame, Frame, InterimTranscriptionFrame, TranscriptionFrame
from pipecat.turns.types import ProcessFrameResult, UserTurnSpeculation
from pipecat.turns.user_stop.eager_match_policy import NormalizedMatch
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import TurnAnalyzerUserTurnStopStrategy

logger = structlog.get_logger(__name__)

_MATCH = NormalizedMatch()


class EarlyReplyTurnStop(TurnAnalyzerUserTurnStopStrategy):
    """TurnAnalyzer stop that overlaps transcript finalization with the LLM."""

    def __init__(self, *, speculation_timeout: float = 4.0, **kwargs):
        super().__init__(**kwargs)
        self._speculation_timeout = speculation_timeout
        self._interim = ""
        self._segments: list[str] = []
        self._speculation: Optional[UserTurnSpeculation] = None
        self._timer: Optional[asyncio.Task] = None
        self._blocked = ""  # a guess the model answered with a tool call
        self._settled = False

    async def _reset(self):
        await self._forget()
        self._interim = ""
        self._segments = []
        self._blocked = ""
        self._settled = False
        await super()._reset()

    def _heard(self) -> str:
        parts = [part for part in self._segments if part]
        if self._interim.strip():
            parts.append(self._interim.strip())
        return " ".join(parts)

    async def process_frame(self, frame: Frame) -> ProcessFrameResult:
        if isinstance(frame, EagerEndOfTurnCancelFrame):
            # The model asked for a tool, or something else withdrew the guess.
            # Remember the text so the next identical interim doesn't start it again.
            if self._speculation is not None:
                self._blocked = self._speculation.text
            await self._forget()
            return await super().process_frame(frame)

        if isinstance(frame, InterimTranscriptionFrame):
            self._interim = frame.text or ""
        result = await super().process_frame(frame)
        if isinstance(frame, (InterimTranscriptionFrame,)) or (
            not self._vad_user_speaking and self._vad_stopped and self._speculation is None
        ):
            await self._consider()
        return result

    async def _handle_vad_user_started_speaking(self, frame):
        # They went on. The guess answers a turn that isn't finished.
        await self._cancel()
        self._interim = ""
        self._blocked = ""
        await super()._handle_vad_user_started_speaking(frame)

    async def _handle_transcription(self, frame: TranscriptionFrame):
        text = (frame.text or "").strip()
        if text and (not self._segments or self._segments[-1] != text):
            self._segments.append(text)
        self._interim = ""
        await super()._handle_transcription(frame)

    async def _maybe_trigger_user_turn_stopped(self):
        if not self._turn_complete or self._settled:
            return
        if not self._wait_for_transcript:
            await self._finish(reuse=False)
            return
        if not (self._text or self._segments):
            return
        if not (self._transcript_finalized or self._timeout_expired):
            return
        await self._finish(reuse=True)

    async def _consider(self) -> None:
        """Run the model on the words heard so far, while the turn is still open."""
        if self._settled or self._vad_user_speaking or not self._vad_stopped:
            return
        text = self._heard()
        if not text:
            return
        if self._speculation is not None and _MATCH.matches(self._speculation.text, text):
            return
        if self._blocked and _MATCH.matches(self._blocked, text):
            return
        if self._speculation is not None:
            await self._cancel()
        self._speculation = UserTurnSpeculation(text=text)
        self._arm_timer()
        logger.debug("turn.early_reply", words=len(text.split()))
        await self.trigger_user_turn_inference_triggered(speculation=self._speculation)

    async def _finish(self, *, reuse: bool) -> None:
        """End the turn. Keep the early reply only when it still matches."""
        self._settled = True
        if self._timeout_task is not None and self._task_manager:
            await self.task_manager.cancel_task(self._timeout_task)
            self._timeout_task = None

        speculation = self._speculation
        final = " ".join(self._segments).strip() or (self._text or "").strip()
        if reuse and speculation is not None and final and _MATCH.matches(speculation.text, final):
            await self._forget()
            logger.debug("turn.early_reply_kept", words=len(final.split()))
            await self.trigger_user_turn_finalized(confirms_speculation=True)
            return

        if speculation is not None:
            logger.debug("turn.early_reply_dropped")
            await self._cancel()
        await self.trigger_user_turn_stopped()

    def _arm_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._timer = loop.create_task(self._expire())

    async def _expire(self) -> None:
        try:
            await asyncio.sleep(self._speculation_timeout)
        except asyncio.CancelledError:
            return
        self._timer = None
        if self._speculation is not None:
            logger.debug("turn.early_reply_expired")
            await self._cancel()

    async def _cancel(self) -> None:
        """Drop the held reply and tell the pipeline, so it is not spoken."""
        if self._speculation is None and self._timer is None:
            return
        await self._forget()
        await self.trigger_user_turn_speculation_cancelled()

    async def _forget(self) -> None:
        """Clear the guess locally. The pipeline already knows, or doesn't need to."""
        self._speculation = None
        timer, self._timer = self._timer, None
        if timer is not None and not timer.done():
            timer.cancel()
            try:
                await timer
            except asyncio.CancelledError:
                pass
