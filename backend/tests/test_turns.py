"""Turn-taking config → Pipecat strategies (every mapping branch)."""

import pytest
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.turns.user_mute import FunctionCallUserMuteStrategy, MuteUntilFirstBotCompleteUserMuteStrategy
from pipecat.turns.user_start import (
    MinWordsUserTurnStartStrategy,
    TranscriptionUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_stop import SpeechTimeoutUserTurnStopStrategy, TurnAnalyzerUserTurnStopStrategy

from app.agents.schema import TurnTakingConfig
from app.agents.speculation import SpeculativeSmartTurnStopStrategy
from app.agents.turns import MuteUntilGreetingPlays, build_turn_params, effective_end_of_turn


def types(strategies):
    return [type(s) for s in strategies]


@pytest.mark.parametrize(
    "mode,expected",
    [("auto", "smart_turn"), ("stt", "smart_turn"), ("smart_turn", "smart_turn"), ("silence", "silence")],
)
def test_effective_end_of_turn(mode, expected):
    # "stt" comes from older documents; the STT doesn't decide turns.
    assert effective_end_of_turn(TurnTakingConfig(end_of_turn=mode)) == expected


def test_smart_turn_by_default():
    strategies, _, _ = build_turn_params(TurnTakingConfig())
    assert types(strategies.start) == [VADUserTurnStartStrategy, TranscriptionUserTurnStartStrategy]
    assert types(strategies.stop) == [SpeculativeSmartTurnStopStrategy]
    assert isinstance(strategies.stop[0], TurnAnalyzerUserTurnStopStrategy)
    assert isinstance(strategies.stop[0]._turn_analyzer, LocalSmartTurnAnalyzerV3)
    # Unsure turns end after the agent's cap, not Pipecat's 3 s default.
    assert strategies.stop[0]._turn_analyzer.params.stop_secs == 1.0


def test_silence_timeout():
    cfg = TurnTakingConfig(end_of_turn="silence", silence_timeout_secs=1.3)
    strategies, _, _ = build_turn_params(cfg)
    assert types(strategies.stop) == [SpeechTimeoutUserTurnStopStrategy]
    assert strategies.stop[0]._user_speech_timeout == 1.3


@pytest.mark.parametrize("words", [0, 1])
def test_any_speech_interrupts_below_two_words(words):
    cfg = TurnTakingConfig(end_of_turn="silence", interruption_min_words=words)
    strategies, _, _ = build_turn_params(cfg)
    assert types(strategies.start) == [VADUserTurnStartStrategy, TranscriptionUserTurnStartStrategy]


def test_min_words_start():
    cfg = TurnTakingConfig(end_of_turn="smart_turn", interruption_min_words=3, interruptions_enabled=False)
    strategies, _, _ = build_turn_params(cfg)
    assert types(strategies.start) == [MinWordsUserTurnStartStrategy]
    assert strategies.start[0]._min_words == 3
    assert strategies.start[0]._enable_interruptions is False


def test_interruptions_disabled_on_every_start_strategy():
    strategies, _, _ = build_turn_params(TurnTakingConfig(interruptions_enabled=False))
    assert all(s._enable_interruptions is False for s in strategies.start)


def test_mute_strategies():
    cfg = TurnTakingConfig(mute_during_first_message=True, mute_during_tool_calls=True)
    _, mutes, _ = build_turn_params(cfg)
    assert types(mutes) == [MuteUntilFirstBotCompleteUserMuteStrategy, FunctionCallUserMuteStrategy]
    # user_first: there is no first message to protect, so never mute for it.
    _, mutes, _ = build_turn_params(cfg, first_message=False)
    assert types(mutes) == [FunctionCallUserMuteStrategy]
    # Not muted for the whole greeting: only until it starts playing.
    _, mutes, _ = build_turn_params(TurnTakingConfig(mute_during_tool_calls=False))
    assert types(mutes) == [MuteUntilGreetingPlays]
    _, mutes, _ = build_turn_params(TurnTakingConfig(mute_during_tool_calls=False), first_message=False)
    assert mutes == []


def test_vad_params():
    cfg = TurnTakingConfig(vad_confidence=0.6, vad_start_secs=0.3, vad_stop_secs=0.5)
    _, _, vad = build_turn_params(cfg)
    assert (vad.confidence, vad.start_secs, vad.stop_secs) == (0.6, 0.3, 0.5)


def test_fresh_strategies_per_call():
    a, _, _ = build_turn_params(TurnTakingConfig())
    b, _, _ = build_turn_params(TurnTakingConfig())
    assert a.start[0] is not b.start[0]


def test_smart_turn_wait_is_configurable():
    strategies, _, _ = build_turn_params(TurnTakingConfig(smart_turn_max_wait_secs=1.6))
    assert strategies.stop[0]._turn_analyzer.params.stop_secs == 1.6


@pytest.mark.parametrize("interim", [True, False])
@pytest.mark.parametrize("words,interrupts", [
    ("रुकिए।", True), ("रुको", True), ("Stop!", True), ("WAIT.", True),
    ("हाँ", False), ("okay", False), ("stopwatch", False), ("one second", True),
])
async def test_explicit_stop_survives_min_words(interim, words, interrupts):
    from unittest.mock import AsyncMock

    from pipecat.frames.frames import BotStartedSpeakingFrame, InterimTranscriptionFrame, TranscriptionFrame
    from pipecat.turns.types import ProcessFrameResult

    strategies, _, _ = build_turn_params(TurnTakingConfig(end_of_turn="silence", interruption_min_words=2))
    strategy = strategies.start[0]
    strategy.trigger_user_turn_started = AsyncMock()
    strategy.trigger_reset_aggregation = AsyncMock()
    await strategy.process_frame(BotStartedSpeakingFrame())
    frame = InterimTranscriptionFrame if interim else TranscriptionFrame
    result = await strategy.process_frame(frame(text=words, user_id="caller", timestamp=""))
    assert (result == ProcessFrameResult.STOP) is interrupts
    assert strategy.trigger_user_turn_started.await_count == int(interrupts)
    assert strategy.trigger_reset_aggregation.await_count == int(not interrupts)


async def test_hello_before_the_greeting_plays_is_muted(monkeypatch):
    """Found by the stress suite: "Hello?" 0.3 s after pick-up, before a slow
    warm-up let the greeting play, cancelled the greeting."""
    from pipecat.frames.frames import BotStartedSpeakingFrame, ErrorFrame, TranscriptionFrame

    from app.agents import turns

    hello = TranscriptionFrame("Hello?", "caller", "2026-12-15T00:00:00Z")
    clock = [100.0]
    monkeypatch.setattr(turns.time, "monotonic", lambda: clock[0])
    mute = MuteUntilGreetingPlays()
    assert await mute.process_frame(hello)
    clock[0] += 1.5
    assert await mute.process_frame(hello)
    assert not await mute.process_frame(BotStartedSpeakingFrame())
    assert not await mute.process_frame(hello)  # playing: the usual interruption rules decide

    failed = MuteUntilGreetingPlays()
    assert await failed.process_frame(hello)
    assert not await failed.process_frame(ErrorFrame("TTS failed"))

    stuck = MuteUntilGreetingPlays()
    assert await stuck.process_frame(hello)
    clock[0] += MuteUntilGreetingPlays.MAX_WAIT_SECS + 0.1
    assert not await stuck.process_frame(hello)  # never left unheard


async def test_speech_starts_a_turn_only_while_the_agent_is_silent():
    """A caller who goes on after a pause must cancel the reply being prepared
    without waiting for a transcript; a backchannel over the agent still needs
    the word threshold."""
    from unittest.mock import AsyncMock

    from pipecat.frames.frames import BotStartedSpeakingFrame, BotStoppedSpeakingFrame, VADUserStartedSpeakingFrame
    from pipecat.turns.types import ProcessFrameResult

    strategies, _, _ = build_turn_params(TurnTakingConfig(interruption_min_words=2))
    strategy = strategies.start[0]
    strategy.trigger_user_turn_started = AsyncMock()
    assert await strategy.process_frame(VADUserStartedSpeakingFrame()) == ProcessFrameResult.STOP
    await strategy.process_frame(BotStartedSpeakingFrame())
    assert await strategy.process_frame(VADUserStartedSpeakingFrame()) == ProcessFrameResult.CONTINUE
    await strategy.process_frame(BotStoppedSpeakingFrame())
    assert await strategy.process_frame(VADUserStartedSpeakingFrame()) == ProcessFrameResult.STOP
    assert strategy.trigger_user_turn_started.await_count == 2
