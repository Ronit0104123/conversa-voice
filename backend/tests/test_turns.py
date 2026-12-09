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
from app.agents.turns import build_turn_params, effective_end_of_turn


def types(strategies):
    return [type(s) for s in strategies]


@pytest.mark.parametrize(
    "mode,expected",
    [("auto", "smart_turn"), ("stt", "smart_turn"), ("smart_turn", "smart_turn"), ("silence", "silence")],
)
def test_effective_end_of_turn(mode, expected):
    # "stt" comes from older documents; Sarvam doesn't detect turns itself.
    assert effective_end_of_turn(TurnTakingConfig(end_of_turn=mode)) == expected


def test_smart_turn_by_default():
    strategies, _, _ = build_turn_params(TurnTakingConfig())
    assert types(strategies.start) == [VADUserTurnStartStrategy, TranscriptionUserTurnStartStrategy]
    assert types(strategies.stop) == [TurnAnalyzerUserTurnStopStrategy]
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
    _, mutes, _ = build_turn_params(TurnTakingConfig(mute_during_tool_calls=False))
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
