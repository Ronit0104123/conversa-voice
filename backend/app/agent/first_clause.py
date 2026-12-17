"""
Speak the first clause of a reply as soon as the LLM has written it.

Pipecat hands the TTS whole sentences, so the caller hears nothing until the
LLM has finished the reply's first sentence, and in Hinglish that sentence
is often long ("जी राहुल, आपके नाम एक running shoes का order है, जिसकी कीमत
…"). Waiting for it was a median 0.38 s of every reply across our calls.

Here a reply's first chunk ends at its first clause break (a comma, colon or
dash followed by a space) once it has a couple of words; everything after
goes by sentence as before, since Azure phrases whole sentences better. A
one-word opener ("जी,") isn't split off: its audio would end before the next
chunk's audio is ready.

When the sanitizer cuts a reply short (at its first question, or the word
cap), nothing follows the last "?" for the aggregator to confirm the sentence
end with, so the question waited until the LLM finished writing the part that
gets dropped: a median 0.6 s before replies that asked a question. The
sanitizer sends ReplyCutFrame instead, and the TTS speaks what it holds.
"""
from __future__ import annotations

from pipecat.frames.frames import AggregatedTextFrame, ControlFrame
from pipecat.services.tts_service import TTSService
from pipecat.utils.text.base_text_aggregator import Aggregation, AggregationType
from pipecat.utils.text.simple_text_aggregator import SimpleTextAggregator

CLAUSE_BREAKS = frozenset(",:—–")
MIN_FIRST_CLAUSE_WORDS = 2


class ReplyCutFrame(ControlFrame):
    """The reply's text is complete: the rest of what the LLM writes is dropped.

    A control frame, so it stays in order behind the reply's last text."""


async def speak_held_text(tts: TTSService) -> None:
    """Send the text the TTS's aggregator is holding to synthesis now."""
    held = await tts._text_aggregator.flush()
    await tts.stop_text_aggregation_metrics()
    if held and held.text.strip():
        await tts._push_tts_frames(AggregatedTextFrame(held.text, held.type, raw_text=held.text))


class FirstClauseTextAggregator(SimpleTextAggregator):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._first_chunk_sent = False

    async def _check_sentence_with_lookahead(self, char: str) -> Aggregation | None:
        if not self._first_chunk_sent and self._ends_first_clause(char):
            clause = self._text.strip()
            await super().reset()
            self._first_chunk_sent = True
            return Aggregation(text=clause, type=AggregationType.SENTENCE)
        sentence = await super()._check_sentence_with_lookahead(char)
        if sentence:
            self._first_chunk_sent = True
        return sentence

    def _ends_first_clause(self, char: str) -> bool:
        # The break must be followed by a space: "₹1,299" isn't a clause.
        if not char.isspace() or len(self._text) < 2 or self._text[-2] not in CLAUSE_BREAKS:
            return False
        return len(self._text.split()) >= MIN_FIRST_CLAUSE_WORDS

    # Each reply starts over: flush() ends a reply, an interruption abandons one.
    async def flush(self) -> Aggregation | None:
        self._first_chunk_sent = False
        return await super().flush()

    async def handle_interruption(self):
        self._first_chunk_sent = False
        await super().handle_interruption()


def speak_first_clause_early(tts: TTSService) -> TTSService:
    """Swap the TTS's sentence aggregator for one that sends the first clause early."""
    current = tts._text_aggregator  # Pipecat builds it in TTSService.__init__ and takes no other
    tts._text_aggregator = FirstClauseTextAggregator(aggregation_type=current._aggregation_type, language=current.language)
    return tts
