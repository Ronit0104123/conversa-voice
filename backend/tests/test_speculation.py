"""The reply is speculated from each caller pause and only kept for the words
the turn actually ends on (app/agents/speculation.py), and Deepgram's empty
finalize reply ends the wait for a transcript (app/agent/deepgram_stt.py)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
from pipecat.frames.frames import (
    EagerEndOfTurnCancelFrame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.utils.asyncio.task_manager import TaskManager

from app.agent.deepgram_stt import FinalizingDeepgramSTTService, TranscriptCompleteFrame
from app.agents.speculation import SpeculativeSmartTurnStopStrategy, same_words


class Analyzer:
    """Smart Turn stand-in whose verdict lands when the test says so."""

    def __init__(self, verdict=EndOfTurnState.COMPLETE):
        self.verdict = verdict
        self.ready = asyncio.Event()
        self.ready.set()
        self.params = SimpleNamespace(stop_secs=1.0)

    async def analyze_end_of_turn(self):
        await self.ready.wait()
        return self.verdict, None

    def append_audio(self, *_):
        return EndOfTurnState.INCOMPLETE

    def set_sample_rate(self, _):
        pass

    def update_vad_start_secs(self, _):
        pass

    def clear(self):
        pass

    async def cleanup(self):
        pass


async def strategy(analyzer=None, veto=None, *, strategy_type=SpeculativeSmartTurnStopStrategy):
    settled = []
    s = strategy_type(turn_analyzer=analyzer or Analyzer(), veto=veto, on_settled=settled.append)
    await s.setup(SimpleNamespace(task_manager=TaskManager(loop=asyncio.get_running_loop()), audio_in_sample_rate=16000))
    s._stt_timeout = 5.0  # the fallback never decides these turns
    s.speculated, s.cancels, s.ends = [], [], []
    s.settled = settled

    async def inference(*, speculation=None):
        s.speculated.append(speculation.text if speculation else None)

    async def finalized(*, enable_user_speaking_frames=None, confirms_speculation=False):
        s.ends.append(confirms_speculation)

    s.trigger_user_turn_inference_triggered = inference
    s.trigger_user_turn_finalized = finalized
    s.trigger_user_turn_speculation_cancelled = AsyncMock(side_effect=lambda: s.cancels.append(1))
    return s


def final(text, finalized=True):
    frame = TranscriptionFrame(text, "caller", "")
    frame.finalized = finalized
    return frame


def interim(text):
    return InterimTranscriptionFrame(text, "caller", "")


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_the_reply_starts_on_the_last_words_while_smart_turn_judges():
    analyzer = Analyzer()
    analyzer.ready.clear()  # Smart Turn is still thinking when the transcript lands
    s = await strategy(analyzer)
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(interim("मेरा नया पता"))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    assert s.speculated == ["मेरा नया पता"]  # at the pause, on what was heard

    await s.process_frame(final("मेरा नया पता है Green Park।"))
    assert s.speculated[-1] == "मेरा नया पता है Green Park।"  # redone on the full words
    assert s.ends == []

    analyzer.ready.set()
    await settle()
    assert s.ends == [True]  # the reply already under way is kept: no second inference
    assert s.speculated.count(None) == 0
    assert s.settled == ["withdrawn", "kept"]


async def test_a_turn_that_ends_on_other_words_is_answered_again():
    s = await strategy()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(interim("हाँ"))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await settle()  # Smart Turn says done before the transcript
    await s.process_frame(final("नहीं"))  # this one ends the turn: no point speculating it
    assert s.speculated == ["हाँ", None]  # the ordinary inference on the committed words
    assert s.ends == [False] and s.cancels == [1]
    assert s.settled == ["redone"]


async def test_speaking_again_withdraws_the_reply_and_a_stale_verdict_is_ignored():
    analyzer = Analyzer()
    analyzer.ready.clear()
    s = await strategy(analyzer)
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("मेरा नंबर है"))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await s.process_frame(VADUserStartedSpeakingFrame())  # the caller goes on
    assert s.cancels == [1] and s.settled == ["withdrawn"]
    analyzer.ready.set()
    await settle()
    assert s.ends == []  # "complete" was about a pause that's over


async def test_a_late_verdict_on_an_earlier_pause_does_not_end_a_later_one():
    # The caller pauses, goes on, and pauses again before Smart Turn has judged
    # either pause. "Complete" for the first says nothing about the second.
    verdicts = []

    class SlowAnalyzer(Analyzer):
        async def analyze_end_of_turn(self):
            verdicts.append(asyncio.get_running_loop().create_future())
            return await verdicts[-1], None

    s = await strategy(SlowAnalyzer())
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("मेरा पता है"))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await settle()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await s.process_frame(final("B दो सौ चार"))
    await settle()
    assert len(verdicts) == 2
    verdicts[0].set_result(EndOfTurnState.COMPLETE)
    await settle()
    assert s.ends == []
    verdicts[1].set_result(EndOfTurnState.COMPLETE)
    await settle()
    assert s.ends == [True]
    await s.cleanup()


async def test_turns_answered_without_the_model_are_not_speculated():
    s = await strategy(veto=lambda text: "गलत नंबर" in text)
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("आपने गलत नंबर मिलाया है", finalized=False))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    assert s.speculated == []


async def test_a_tool_call_withdraws_the_speculation_downstream():
    s = await strategy()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("हाँ confirm कर दो", finalized=False))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await s.process_frame(EagerEndOfTurnCancelFrame())
    await s.process_frame(TranscriptCompleteFrame())
    await settle()
    assert s.speculated == ["हाँ confirm कर दो", None]  # answered normally; the tool runs then
    assert s.ends == [False] and s.settled == ["withdrawn"]


async def test_an_empty_finalize_reply_ends_the_turn_without_the_fallback():
    s = await strategy()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("जी हाँ", finalized=False))  # Deepgram sent it on its own
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await settle()
    assert s.ends == []  # still waiting: the words might not all be in
    await s.process_frame(TranscriptCompleteFrame())
    await settle()
    assert s.ends == [True]


def test_words_compare_without_case_or_punctuation_but_with_matras():
    assert same_words("PIN code चार, एक।", "pin code चार एक")
    assert not same_words("वो है", "वो हैं")
    assert not same_words("हाँ", "हाँ नहीं")


async def test_deepgram_signals_an_empty_finalize_only_when_none_is_outstanding():
    from deepgram.listen.v1 import ListenV1Results

    stt = FinalizingDeepgramSTTService(api_key="k")
    pushed = []

    async def push(frame, direction=None):
        pushed.append(frame)

    stt.push_frame = push

    def answer(text):
        return ListenV1Results.model_construct(
            type="Results", is_final=True, from_finalize=True,
            channel={"alternatives": [{"transcript": text}]},
        )

    stt.request_finalize()
    stt.request_finalize()  # the caller paused twice
    stt.confirm_finalize()
    await stt._on_message(answer(""))
    assert not any(isinstance(f, TranscriptCompleteFrame) for f in pushed)
    await stt._on_message(answer(""))
    assert isinstance(pushed[-1], TranscriptCompleteFrame)
    assert not stt._finalize_pending  # the next turn's first words aren't marked final


async def test_words_still_only_in_an_interim_dont_confirm_a_reply():
    """A turn that ends on the fallback timer before the last words are final
    commits only the finals: a reply written for more words is redone."""
    s = await strategy()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("मेरा नंबर है", finalized=False))
    await s.process_frame(interim("नौ आठ"))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await settle()
    assert s.speculated == ["मेरा नंबर है नौ आठ"]
    await s.trigger_user_turn_stopped()  # the fallback timer
    assert s.ends == [False] and s.speculated[-1] is None


async def test_the_llm_can_withdraw_the_held_reply_directly():
    from pipecat.turns.types import UserTurnSpeculation

    settled = []
    strategy = SpeculativeSmartTurnStopStrategy(turn_analyzer=None, on_settled=settled.append)
    strategy._speculation = UserTurnSpeculation(text="Order confirm कर दीजिए")
    strategy.withdrawn_downstream()
    strategy.withdrawn_downstream()
    assert strategy._speculation is None and settled == ["withdrawn"]


async def test_the_reply_starts_at_a_short_pause_and_is_withdrawn_if_they_go_on():
    s = await strategy()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("मेरा नया address है", finalized=False))
    await s.early_pause()
    assert s.speculated == ["मेरा नया address है"]  # before the VAD stop
    await s.process_frame(final("B दो सौ चार"))  # the early finalize's answer: redone at once
    assert s.speculated[-1] == "मेरा नया address है B दो सौ चार"
    s._transcript_finalized = True
    await s.resumed()  # they go on before the stop
    assert s.cancels == [1, 1] and not s._transcript_finalized
    assert s.ends == []


async def test_a_short_pause_keeps_its_reply_when_the_turn_ends_on_the_same_words():
    s = await strategy()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("हाँ confirm कर दो।", finalized=False))
    await s.early_pause()
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))  # no second inference
    await s.process_frame(TranscriptCompleteFrame())
    await settle()
    assert s.speculated == ["हाँ confirm कर दो।"] and s.ends == [True] and s.settled == ["kept"]


async def test_a_short_pause_while_quiet_or_already_stopped_does_nothing():
    s = await strategy()
    await s.early_pause()
    await s.resumed()
    assert s.speculated == [] and s.cancels == []


def test_what_counts_as_a_finished_sentence():
    from app.agents.speculation import ends_sentence

    assert ends_sentence("मैं इसे cancel करना चाहता हूं.") and ends_sentence("क्या कल आएगा?")
    assert ends_sentence("ठीक है।")
    assert not ends_sentence("B दो सौ चार") and not ends_sentence("वाकड़, पुणे,") and not ends_sentence("।")


async def finished_sentence_turn(text, verdict=EndOfTurnState.INCOMPLETE, cap=1.0):
    from app.agents import speculation

    analyzer = Analyzer(verdict)
    analyzer.params.stop_secs = cap
    s = await strategy(analyzer)
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final(text))
    frame = VADUserStoppedSpeakingFrame(stop_secs=0.2)
    frame.timestamp = __import__("time").time() + 0.2 - speculation.FINISHED_SENTENCE_WAIT_SECS + 0.05  # the wait ends in 50 ms
    await s.process_frame(frame)
    await settle()
    assert s.ends == []  # not before the wait
    await asyncio.sleep(0.1)
    await settle()
    return s


async def test_a_finished_sentence_ends_the_turn_before_smart_turns_full_wait():
    s = await finished_sentence_turn("मैं इसे cancel करना चाहता हूं.")
    assert s.ends == [True]
    assert not s.smart_turn_sure  # a fallback ended it, not Smart Turn


async def test_smart_turns_own_verdict_is_marked_sure_until_the_caller_speaks():
    s = await strategy(Analyzer(EndOfTurnState.COMPLETE))
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("हां, confirm कर दो."))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await settle()
    assert s.smart_turn_sure
    assert s.last_turn_text == "हां, confirm कर दो."
    await s.process_frame(VADUserStartedSpeakingFrame())
    assert not s.smart_turn_sure


async def test_a_fragment_waits_out_smart_turns_full_wait():
    s = await finished_sentence_turn("B दो सौ चार")
    assert s.ends == []
    s = await finished_sentence_turn("वाकड़, पुणे,")
    assert s.ends == []


async def test_speaking_again_cancels_the_finished_sentence_wait():
    from app.agents import speculation

    s = await strategy(Analyzer(EndOfTurnState.INCOMPLETE))
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(final("ठीक है।"))
    frame = VADUserStoppedSpeakingFrame(stop_secs=0.2)
    frame.timestamp = __import__("time").time() + 0.2 - speculation.FINISHED_SENTENCE_WAIT_SECS + 0.05  # the wait ends in 50 ms
    await s.process_frame(frame)
    await settle()
    await s.process_frame(VADUserStartedSpeakingFrame())
    await asyncio.sleep(0.1)
    await settle()
    assert s.ends == []


async def test_final_veto_overrides_a_matching_speculation():
    # A question can become a routine answer once the final punctuation arrives.
    s = await strategy(veto=lambda text: text == "हाँ।")
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(interim("हाँ?"))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await settle()
    await s.process_frame(final("हाँ।"))
    assert same_words("हाँ?", "हाँ।")
    assert s.speculated == ["हाँ?", None]
    assert s.ends == [False] and s.cancels == [1]
    await s.cleanup()


async def test_final_veto_overrides_a_reply_to_the_very_same_words():
    # The guard can change its mind on the committed text alone: no question
    # mark differs here, so only the veto keeps the held reply back.
    s = await strategy(veto=lambda text: text == "हाँ।")
    await s.process_frame(VADUserStartedSpeakingFrame())
    await s.process_frame(interim("हाँ"))
    await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await settle()
    await s.process_frame(final("हाँ।"))
    assert s.speculated == ["हाँ", None]
    assert s.ends == [False] and s.settled == ["redone"]
    await s.cleanup()


async def test_a_dictation_pause_does_not_release_a_matching_held_reply():
    from app.agents.turns import OrderTurnStopStrategy

    s = await strategy(strategy_type=OrderTurnStopStrategy)
    try:
        await s.process_frame(VADUserStartedSpeakingFrame())
        await s.process_frame(final("नया address है"))
        await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
        await settle()
        assert s.speculated == ["नया address है"]
        assert s._pending_stop is not None and not s.ends
        await s.process_frame(VADUserStartedSpeakingFrame())
        await settle()
        assert s._pending_stop is None and not s.ends
        assert s.settled == ["withdrawn"] and s.cancels == [1]
        await s.process_frame(final("Green Park, Pune, PIN 411045"))
        await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
        await settle()
        assert s.ends == [True]
        assert s.speculated[-1] == "नया address है Green Park, Pune, PIN 411045"
    finally:
        await s.cleanup()


async def test_final_order_phrase_does_not_wait_on_stalled_acoustic_model():
    from functools import partial

    from app.agents.turns import OrderTurnStopStrategy

    analyzer = Analyzer()
    analyzer.ready.clear()
    s = await strategy(analyzer, strategy_type=partial(OrderTurnStopStrategy, auto=True))
    s._stt_timeout = 0.9
    try:
        await s.process_frame(VADUserStartedSpeakingFrame())
        await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.95))
        await settle()
        assert not s.ends
        await s.process_frame(final("हाँ बोलिए।"))
        assert s.ends == [True]
        await s.handle_user_turn_stopped()
        analyzer.ready.set()
        await settle()
        assert s.ends == [True]
    finally:
        await s.cleanup()


async def test_question_cannot_release_a_held_order_instruction():
    s = await strategy()
    try:
        await s.process_frame(VADUserStartedSpeakingFrame())
        await s.process_frame(interim("order confirm कर दो"))
        await s.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
        await settle()
        await s.process_frame(final("order confirm कर दो?"))
        assert s.cancels == [1]
        assert s.ends == [False]
    finally:
        await s.cleanup()
