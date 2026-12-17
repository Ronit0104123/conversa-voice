"""
Speak the first clause of a reply as soon as the LLM has written it.

Pipecat hands the TTS whole sentences, so the caller hears nothing until the
LLM has finished the reply's first sentence, and in Hinglish that sentence
is often long ("जी राहुल, आपके नाम एक running shoes का order है, जिसकी कीमत
…"). Waiting for it was a median 0.38 s of every reply across our calls.

Here a reply's first chunk ends at its first clause break (a comma, colon or
dash followed by a space) once it has a couple of words. A sentence with no
break is cut after a handful of words instead, so a long Hinglish line still
reaches the voice before the model has finished it. Everything after goes by
sentence as before, since Azure phrases whole sentences better. A one-word
opener ("जी,") isn't split off: its audio would end before the next chunk's
audio is ready.
"""
from __future__ import annotations

from pipecat.services.tts_service import TTSService
from pipecat.utils.text.base_text_aggregator import Aggregation, AggregationType
from pipecat.utils.text.simple_text_aggregator import SimpleTextAggregator

CLAUSE_BREAKS = frozenset(",:—–")
MIN_FIRST_CLAUSE_WORDS = 2
# Long enough that the first chunk is still playing when the next one is ready.
FIRST_CHUNK_WORDS = 6


class FirstClauseTextAggregator(SimpleTextAggregator):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._first_chunk_sent = False

    async def _check_sentence_with_lookahead(self, char: str) -> Aggregation | None:
        if not self._first_chunk_sent and (self._ends_first_clause(char) or self._ends_word_chunk(char)):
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

    def _ends_word_chunk(self, char: str) -> bool:
        # No comma yet. Send the words we already have once there are enough
        # of them to cover the next synthesis, instead of waiting for the period.
        return char.isspace() and len(self._text.split()) >= FIRST_CHUNK_WORDS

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
