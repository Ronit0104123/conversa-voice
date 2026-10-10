"""Turn-taking config → Pipecat strategies (every mapping branch)."""
import asyncio

import pytest
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.clocks.system_clock import SystemClock
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
)
from pipecat.processors.frame_processor import FrameProcessorSetup
from pipecat.turns.user_mute import FunctionCallUserMuteStrategy, MuteUntilFirstBotCompleteUserMuteStrategy
from pipecat.turns.user_start import (
    ExternalUserTurnStartStrategy,
    MinWordsUserTurnStartStrategy,
    TranscriptionUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_stop import (
    ExternalUserTurnStopStrategy,
    SpeechTimeoutUserTurnStopStrategy,
    TurnAnalyzerUserTurnStopStrategy,
)
from pipecat.turns.user_turn_controller import UserTurnController
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies
from pipecat.utils.asyncio.task_manager import TaskManager

from app.agents.schema import TurnTakingConfig
from app.agents.turns import build_turn_params, effective_end_of_turn


def types(strategies):
    return [type(s) for s in strategies]


@pytest.mark.parametrize(
    "mode,owns,expected",
    [
        ("auto", True, "stt"),
        ("auto", False, "smart_turn"),
        ("stt", True, "stt"),
        ("stt", False, "smart_turn"),  # only Flux detects turns itself
        ("smart_turn", True, "smart_turn"),
        ("silence", True, "silence"),
        ("silence", False, "silence"),
    ],
)
def test_effective_end_of_turn(mode, owns, expected):
    assert effective_end_of_turn(TurnTakingConfig(end_of_turn=mode), owns) == expected


@pytest.mark.parametrize("interrupt", [True, False])
def test_flux_uses_external_strategies(interrupt):
    strategies, _, _ = build_turn_params(TurnTakingConfig(interruptions_enabled=interrupt), stt_owns_turns=True)
    assert isinstance(strategies, ExternalUserTurnStrategies)
    assert strategies.enable_interruptions is interrupt
    assert types(strategies.start) == [ExternalUserTurnStartStrategy]
    assert types(strategies.stop) == [ExternalUserTurnStopStrategy]
    assert strategies.start[0]._enable_interruptions is interrupt


def test_smart_turn_without_flux():
    strategies, _, _ = build_turn_params(TurnTakingConfig(), stt_owns_turns=False)
    assert types(strategies.start) == [VADUserTurnStartStrategy, TranscriptionUserTurnStartStrategy]
    assert types(strategies.stop) == [TurnAnalyzerUserTurnStopStrategy]
    assert isinstance(strategies.stop[0]._turn_analyzer, LocalSmartTurnAnalyzerV3)


def test_explicit_smart_turn_with_flux():
    strategies, _, _ = build_turn_params(TurnTakingConfig(end_of_turn="smart_turn"), stt_owns_turns=True)
    assert not isinstance(strategies, ExternalUserTurnStrategies)
    assert types(strategies.stop) == [TurnAnalyzerUserTurnStopStrategy]


def test_silence_timeout():
    cfg = TurnTakingConfig(end_of_turn="silence", silence_timeout_secs=1.3)
    strategies, _, _ = build_turn_params(cfg, stt_owns_turns=False)
    assert types(strategies.stop) == [SpeechTimeoutUserTurnStopStrategy]
    assert strategies.stop[0]._user_speech_timeout == 1.3


@pytest.mark.parametrize("words", [0, 1])
def test_any_speech_interrupts_below_two_words(words):
    cfg = TurnTakingConfig(end_of_turn="silence", interruption_min_words=words)
    strategies, _, _ = build_turn_params(cfg, stt_owns_turns=False)
    assert types(strategies.start) == [VADUserTurnStartStrategy, TranscriptionUserTurnStartStrategy]


def test_min_words_start():
    cfg = TurnTakingConfig(end_of_turn="smart_turn", interruption_min_words=3, interruptions_enabled=False)
    strategies, _, _ = build_turn_params(cfg, stt_owns_turns=False)
    assert types(strategies.start) == [MinWordsUserTurnStartStrategy]
    assert strategies.start[0]._min_words == 3
    assert strategies.start[0]._enable_interruptions is False


def test_interruptions_disabled_on_every_start_strategy():
    strategies, _, _ = build_turn_params(TurnTakingConfig(interruptions_enabled=False), stt_owns_turns=False)
    assert all(s._enable_interruptions is False for s in strategies.start)


def test_flux_with_min_words():
    strategies, _, _ = build_turn_params(TurnTakingConfig(interruption_min_words=2), stt_owns_turns=True)
    assert types(strategies.start) == [MinWordsUserTurnStartStrategy]
    assert types(strategies.stop) == [ExternalUserTurnStopStrategy]


def test_mute_strategies():
    cfg = TurnTakingConfig(mute_during_first_message=True, mute_during_tool_calls=True)
    _, mutes, _ = build_turn_params(cfg, stt_owns_turns=True)
    assert types(mutes) == [MuteUntilFirstBotCompleteUserMuteStrategy, FunctionCallUserMuteStrategy]
    # user_first: there is no first message to protect, so never mute for it.
    _, mutes, _ = build_turn_params(cfg, stt_owns_turns=True, first_message=False)
    assert types(mutes) == [FunctionCallUserMuteStrategy]
    _, mutes, _ = build_turn_params(TurnTakingConfig(mute_during_tool_calls=False), stt_owns_turns=True)
    assert mutes == []


def test_vad_params():
    cfg = TurnTakingConfig(vad_confidence=0.6, vad_start_secs=0.3, vad_stop_secs=0.5)
    _, _, vad = build_turn_params(cfg, stt_owns_turns=False)
    assert (vad.confidence, vad.start_secs, vad.stop_secs) == (0.6, 0.3, 0.5)


def test_fresh_strategies_per_call():
    a, _, _ = build_turn_params(TurnTakingConfig(), stt_owns_turns=True)
    b, _, _ = build_turn_params(TurnTakingConfig(), stt_owns_turns=True)
    assert a.start[0] is not b.start[0]


async def test_flux_min_words_drives_real_turns():
    """Flux + min words, run through Pipecat's UserTurnController with the frames
    Flux emits: a backchannel while the agent talks never starts a turn; a
    longer sentence starts one (interrupting) and Flux's end of turn ends it."""
    strategies, _, _ = build_turn_params(TurnTakingConfig(interruption_min_words=3), stt_owns_turns=True)
    controller = UserTurnController(user_turn_strategies=strategies, user_turn_stop_timeout=5.0)
    events = []

    @controller.event_handler("on_user_turn_started")
    async def started(_c, _strategy, params):
        events.append(("started", params.enable_interruptions))

    @controller.event_handler("on_user_turn_stopped")
    async def stopped(_c, _strategy, _params):
        events.append(("stopped",))

    @controller.event_handler("on_reset_aggregation")
    async def reset(_c, _strategy):
        events.append(("reset",))

    for name in ("on_push_frame", "on_broadcast_frame"):
        controller.add_event_handler(name, lambda *a, **k: asyncio.sleep(0))

    await controller.setup(
        FrameProcessorSetup(clock=SystemClock(), task_manager=TaskManager(loop=asyncio.get_running_loop()), pipeline_worker=None)
    )
    await controller.start()

    async def flux_turn(text):
        await controller.process_frame(ProposedUserStartedSpeakingFrame())
        await controller.process_frame(TranscriptionFrame(text, "caller", "now", finalized=True))
        await controller.process_frame(ProposedUserStoppedSpeakingFrame())
        await asyncio.sleep(0.05)

    try:
        await controller.process_frame(BotStartedSpeakingFrame())
        await flux_turn("Mm-hmm.")
        assert events == [("reset",)]  # ignored: aggregation dropped, no turn

        await flux_turn("Wait, actually I meant Tuesday.")
        assert events[1:] == [("started", True), ("stopped",)]

        await controller.process_frame(BotStoppedSpeakingFrame())
        events.clear()
        await flux_turn("Yes.")  # agent silent: a single word is a turn
        assert events == [("started", True), ("stopped",)]
    finally:
        await controller.stop()
        await controller.cleanup()
