"""
Deepgram STT that says when the caller's words are all in.

At each VAD stop Pipecat asks Deepgram to finalize. The turn then ends when
Deepgram's finalized transcript arrives, or, failing that, a fixed time after
the caller stopped (`ttfs_p99_latency`, 0.35 s by default). Two things made
turns end before the last words were in:

  - From our servers the finalized transcript takes 0.4-0.5 s from the end of
    speech, so the 0.35 s fallback usually won. The turn ended on the words
    heard so far; the rest arrived as a new turn that interrupted the reply
    and asked the LLM again (1.9-3.5 s before the caller heard anything).
  - When Deepgram had already sent the last words on its own, its reply to
    the finalize is empty. Pipecat pushes nothing for it, so the turn could
    only end on the fallback, and its "finalized" mark stayed pending and
    landed on the first transcript of the caller's next turn.

Here an empty finalize reply clears that mark and sends TranscriptCompleteFrame,
which the turn strategy (app/agents/speculation.py) takes as the finalized
transcript. With that, the fallback only covers a lost reply and can be
set to what this deployment measures (config/models.yaml).
"""
from __future__ import annotations

from deepgram.listen.v1 import ListenV1Finalize, ListenV1Results
from pipecat.frames.frames import ControlFrame
from pipecat.services.deepgram.stt import DeepgramSTTService


class TranscriptCompleteFrame(ControlFrame):
    """Deepgram confirmed a finalize that had nothing new: every word heard
    before the VAD stop has been sent. A control frame, so it stays behind
    the transcripts it vouches for."""


class FinalizingDeepgramSTTService(DeepgramSTTService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Finalizes sent and not yet answered. A caller who speaks again
        # mid-pause sends another; only the last answer covers every word.
        self._finalizes_out = 0

    async def finalize_early(self) -> None:
        """Ask for the words so far before the VAD stop (app/agents/early_pause.py)."""
        if self._connection:
            self.request_finalize()
            await self._connection.send_finalize(ListenV1Finalize(type="Finalize"))

    def request_finalize(self):
        self._finalizes_out += 1
        super().request_finalize()

    async def _on_message(self, message):
        answer = isinstance(message, ListenV1Results) and message.is_final and bool(getattr(message, "from_finalize", False))
        if answer:
            self._finalizes_out = max(0, self._finalizes_out - 1)
        await super()._on_message(message)
        alternatives = message.channel.alternatives if answer and message.channel else None
        if alternatives and not alternatives[0].transcript:
            self._finalize_pending = False  # nothing left for it to mark
            if self._finalizes_out == 0:
                await self.push_frame(TranscriptCompleteFrame())
