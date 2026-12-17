"""The reply starts on the interim transcript and is kept only when the final matches."""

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

from app.agents.early_turn import EarlyReplyTurnStop


class _Analyzer:
    params = SimpleNamespace(stop_secs=1.0)

    def set_sample_rate(self, _rate):
        pass

    async def cleanup(self):
        pass

    def clear(self):
        pass

    def update_vad_start_secs(self, _secs):
        pass

    def append_audio(self, _audio, _speaking):
        return EndOfTurnState.INCOMPLETE

    async def analyze_end_of_turn(self):
        return EndOfTurnState.INCOMPLETE, None


def strategy() -> EarlyReplyTurnStop:
    stop = EarlyReplyTurnStop(turn_analyzer=_Analyzer(), speculation_timeout=30)
    stop.trigger_user_turn_inference_triggered = AsyncMock()
    stop.trigger_user_turn_finalized = AsyncMock()
    stop.trigger_user_turn_stopped = AsyncMock()
    stop.trigger_user_turn_speculation_cancelled = AsyncMock()
    return stop


def interim(text: str) -> InterimTranscriptionFrame:
    return InterimTranscriptionFrame(text, "caller", "2026-12-16T00:00:00Z")


def final(text: str) -> TranscriptionFrame:
    frame = TranscriptionFrame(text, "caller", "2026-12-16T00:00:00Z")
    frame.finalized = True
    return frame


async def test_a_pause_starts_the_reply_from_the_interim():
    stop = strategy()
    stop._vad_stopped = True
    await stop.process_frame(interim("हाँ जी बोलिए"))
    stop.trigger_user_turn_inference_triggered.assert_awaited_once()
    guess = stop.trigger_user_turn_inference_triggered.await_args.kwargs["speculation"]
    assert guess.text == "हाँ जी बोलिए"
    stop.trigger_user_turn_stopped.assert_not_awaited()
    await stop._forget()


async def test_the_same_interim_does_not_start_a_second_reply():
    stop = strategy()
    stop._vad_stopped = True
    await stop.process_frame(interim("हाँ जी"))
    await stop.process_frame(interim("हाँ जी"))
    assert stop.trigger_user_turn_inference_triggered.await_count == 1
    await stop._forget()


async def test_a_matching_final_keeps_the_reply():
    stop = strategy()
    stop._vad_stopped = True
    await stop.process_frame(interim("haan ji"))
    stop._turn_complete = True
    await stop.process_frame(final("haan ji."))
    stop.trigger_user_turn_finalized.assert_awaited_once()
    assert stop.trigger_user_turn_finalized.await_args.kwargs["confirms_speculation"] is True
    stop.trigger_user_turn_stopped.assert_not_awaited()
    stop.trigger_user_turn_speculation_cancelled.assert_not_awaited()


async def test_a_different_final_drops_the_reply_and_runs_again():
    stop = strategy()
    stop._vad_stopped = True
    await stop.process_frame(interim("order cancel"))
    stop._turn_complete = True
    await stop.process_frame(final("order confirm kar do"))
    stop.trigger_user_turn_speculation_cancelled.assert_awaited()
    stop.trigger_user_turn_stopped.assert_awaited_once()
    stop.trigger_user_turn_finalized.assert_not_awaited()


async def test_the_caller_resuming_drops_the_reply():
    stop = strategy()
    stop._vad_stopped = True
    await stop.process_frame(interim("मेरा address है"))
    await stop.process_frame(VADUserStartedSpeakingFrame(start_secs=0.2))
    stop.trigger_user_turn_speculation_cancelled.assert_awaited()
    assert stop._speculation is None


async def test_a_withdrawn_guess_is_not_started_again_for_the_same_words():
    stop = strategy()
    stop._vad_stopped = True
    await stop.process_frame(interim("slot book kar do"))
    await stop.process_frame(EagerEndOfTurnCancelFrame())
    await stop.process_frame(interim("slot book kar do"))
    assert stop.trigger_user_turn_inference_triggered.await_count == 1
    await stop._forget()


async def test_vad_stop_with_words_already_heard_starts_the_reply():
    """The interim often arrives before the silence that ends the turn."""
    stop = strategy()

    class Manager:
        def create_task(self, coro, name=None):
            coro.close()
            return None

        async def cancel_task(self, _task):
            pass

    stop._task_manager = Manager()
    await stop.process_frame(interim("kal subah"))
    stop.trigger_user_turn_inference_triggered.assert_not_awaited()
    await stop.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))
    stop.trigger_user_turn_inference_triggered.assert_awaited()
    assert stop.trigger_user_turn_inference_triggered.await_args.kwargs["speculation"].text == "kal subah"
    await stop._forget()
