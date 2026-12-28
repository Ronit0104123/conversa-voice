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
    ("रुकिए।", True), ("रुको", True), ("Stop!", True), ("WAIT.", True), ("रुक", True), ("pause", True),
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


@pytest.mark.parametrize("order_call,words,interim,should_interrupt", [
    (True, 2, None, True),
    (True, 2, "हाँ", False),
    (False, 2, None, False),
    (True, 3, None, False),
])
async def test_sustained_overlap_while_waiting_for_asr(order_call, words, interim, should_interrupt):
    from unittest.mock import AsyncMock

    from pipecat.frames.frames import (
        BotStartedSpeakingFrame, InputAudioRawFrame, InterimTranscriptionFrame, VADUserStartedSpeakingFrame,
    )

    config = TurnTakingConfig(end_of_turn="silence", interruption_min_words=words)
    strategy = build_turn_params(config, order_call=order_call)[0].start[0]
    strategy.trigger_user_turn_started = AsyncMock()
    strategy.trigger_reset_aggregation = AsyncMock()
    await strategy.process_frame(BotStartedSpeakingFrame())
    await strategy.process_frame(VADUserStartedSpeakingFrame(start_secs=0.2))
    if interim:
        await strategy.process_frame(InterimTranscriptionFrame(interim, "user", ""))
    audio = InputAudioRawFrame(audio=bytes(640), sample_rate=16000, num_channels=1)
    for _ in range(20):
        await strategy.process_frame(audio)
    assert strategy.trigger_user_turn_started.await_count == int(should_interrupt)


async def test_idle_agent_starts_on_speech_before_the_first_digit():
    from unittest.mock import AsyncMock

    from pipecat.frames.frames import VADUserStartedSpeakingFrame

    cfg = TurnTakingConfig(end_of_turn="silence", interruption_min_words=2)
    strategy = build_turn_params(cfg, order_call=True)[0].start[0]
    strategy.trigger_user_turn_started = AsyncMock()
    await strategy.process_frame(VADUserStartedSpeakingFrame(start_secs=0.2))
    strategy.trigger_user_turn_started.assert_awaited_once()


async def test_dictation_stop_cancels_on_speech_and_fires_once_on_silence(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, Mock

    from pipecat.frames.frames import TranscriptionFrame, VADUserStartedSpeakingFrame

    from app.agents.turns import OrderTurnStopStrategy

    strategy = OrderTurnStopStrategy(turn_analyzer=Mock())
    monkeypatch.setattr(strategy, "_task_manager", Mock(create_task=lambda coro, name: asyncio.create_task(coro)))
    stop = AsyncMock()
    monkeypatch.setattr(TurnAnalyzerUserTurnStopStrategy, "trigger_user_turn_stopped", stop)
    monkeypatch.setattr("app.agents.turns.pause_for", lambda text, **kwargs: 0.02 if text.endswith("110") else 0)
    await strategy.process_frame(VADUserStartedSpeakingFrame())
    await strategy.process_frame(TranscriptionFrame("PIN 110", "user", ""))
    await strategy.trigger_user_turn_stopped()
    await strategy.process_frame(VADUserStartedSpeakingFrame())
    await asyncio.sleep(0.04)
    stop.assert_not_awaited()
    await strategy.process_frame(TranscriptionFrame("001", "user", ""))
    await strategy.trigger_user_turn_stopped()
    stop.assert_awaited_once()
    await strategy.handle_user_turn_stopped()
    await strategy.process_frame(TranscriptionFrame("PIN 110", "user", ""))
    await strategy.trigger_user_turn_stopped()
    await strategy.trigger_user_turn_stopped()
    await asyncio.sleep(0.04)
    assert stop.await_count == 2


def test_dictation_wait_uses_existing_silence_and_ends_after_the_pin():
    from app.agent.dictation import pause_for

    address = "नया address है बी दो सौ चार Green Park Society near हनुमान मंदिर."
    assert pause_for(address, segments=4, quiet=1.2) == pytest.approx(0.35)
    assert pause_for(address, segments=4, quiet=1.7) == 0
    assert pause_for(address + " पिन कोड ११ ०००१", segments=5, quiet=0.4) == 0
    assert pause_for("जी हां, बिल्कुल सही है.", after_address=True, quiet=0.5) == pytest.approx(1.6)
    assert pause_for("जी हां, बिल्कुल सही है. अब order confirm करें.", after_address=True) == 0
    assert pause_for("जी हां, बिल्कुल सही है.") == 0


def test_only_hold_fragments_that_can_still_be_continued():
    from app.agent.dictation import pause_for

    assert pause_for("मेरा नया पता है Green Park पुणे,", quiet=2.4) == pytest.approx(0.2)
    assert pause_for("मेरा नया पता है Green Park पुणे,", segments=2, quiet=2.4) == pytest.approx(0.2)
    assert pause_for("रुकिए,", quiet=0.65) == pytest.approx(0.35)
    assert pause_for("मैं राहुल नहीं हूं.", quiet=1.5) == pytest.approx(0.35)
    assert pause_for("नया address है B 204 Green Park, वाकड़, पुणे,", segments=4, quiet=1.6) == 0
    assert pause_for("रुकिए, मैं राहुल नहीं हूं.", quiet=1.5) == pytest.approx(0.35)
    assert pause_for("रुकिए, मैं राहुल नहीं हूं. गलत नंबर मिलाया है.") == 0
    assert pause_for("I'm not interested.") == 0
    assert pause_for("मेरा number है नौ आठ सात छह पांच. नहीं,", quiet=1.2) == pytest.approx(0.3)
    assert pause_for("मेरा number है नौ आठ सात छह पांच. नहीं, मैंने कहा नौ आठ सात छह चार.") == 0
    assert pause_for("My number is 98765 43210") == 0


@pytest.mark.parametrize("line,complete", [
    ("हां, यह सही है. अब order confirm कर दीजिए.", True),
    ("जी हां, बिल्कुल सही है। अब इस order को confirm करें।", True),
    ("That's right, please confirm my order.", True),
    ("हाँ सही है", False),
    ("जी हां, order confirm कर दो.", False),
    ("हाँ सही है अब order confirm मत कर दो", False),
    ("सही है अब order confirm कर दो, लेकिन एक मिनट", False),
    ("That's correct. Confirm my order?", False),
])
def test_explicit_post_readback_confirmation(line, complete):
    from app.agent.dictation import complete_readback_confirmation

    assert complete_readback_confirmation(line) == complete


async def test_readback_hint_waits_for_final_silence_and_honors_manual_settings(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from app.agents.turns import OrderTurnStopStrategy

    stop = AsyncMock()
    monkeypatch.setattr(TurnAnalyzerUserTurnStopStrategy, "trigger_user_turn_stopped", stop)
    s = OrderTurnStopStrategy(turn_analyzer=Mock(), auto=True)
    s._text = "हां, यह सही है. अब order confirm कर दीजिए."
    s._parts = [s._text]
    s._after_address = s._vad_stopped = s._transcript_finalized = s._timeout_expired = True
    for flag in ("_auto", "_after_address", "_vad_stopped", "_transcript_finalized", "_timeout_expired", "_vad_user_speaking"):
        original = getattr(s, flag)
        setattr(s, flag, not original)
        await s._maybe_trigger_user_turn_stopped()
        stop.assert_not_awaited()
        setattr(s, flag, original)
    await s._maybe_trigger_user_turn_stopped()
    stop.assert_awaited_once()


@pytest.mark.parametrize("first", [
    "धन्यवाद", "ठीक है,", "ठीक है, धन्यवाद.", "Thank you, रिया.", "Thank you. मैं इंतज़ार करूंगा delivery का.",
])
async def test_auto_acknowledgment_allows_another_phrase_before_goodbye(monkeypatch, first):
    from unittest.mock import AsyncMock, Mock
    from pipecat.frames.frames import TranscriptionFrame, VADUserStartedSpeakingFrame
    from app.agents.turns import OrderTurnStopStrategy

    strategy = OrderTurnStopStrategy(turn_analyzer=Mock(), auto=True)
    pending = Mock()

    def hold(coro, name):
        coro.close()
        return pending

    monkeypatch.setattr(strategy, "_task_manager", Mock(create_task=hold))
    stop = AsyncMock()
    monkeypatch.setattr(TurnAnalyzerUserTurnStopStrategy, "trigger_user_turn_stopped", stop)
    await strategy.process_frame(VADUserStartedSpeakingFrame())
    await strategy.process_frame(TranscriptionFrame(first, "user", ""))
    await strategy.trigger_user_turn_stopped()
    stop.assert_not_awaited()
    await strategy.process_frame(VADUserStartedSpeakingFrame())
    pending.cancel.assert_called_once()
    await strategy.process_frame(TranscriptionFrame("आपका भी शुभ दिन हो.", "user", ""))
    await strategy.trigger_user_turn_stopped()
    stop.assert_awaited_once()


@pytest.mark.parametrize("phrase", ["हाँ, बोलिए।", "धन्यवाद, अलविदा।", "address बदल गया है"])
async def test_short_order_turn_requires_final_transcript_and_stable_silence(monkeypatch, phrase):
    from unittest.mock import AsyncMock, Mock

    from app.agents.turns import OrderTurnStopStrategy

    stop = AsyncMock()
    monkeypatch.setattr(TurnAnalyzerUserTurnStopStrategy, "trigger_user_turn_stopped", stop)
    s = OrderTurnStopStrategy(turn_analyzer=Mock(), auto=True)
    s._parts = [phrase]
    s._text = phrase
    s._vad_stopped = s._transcript_finalized = s._timeout_expired = True
    for flag in ("_auto", "_after_address", "_vad_stopped", "_transcript_finalized", "_timeout_expired", "_vad_user_speaking"):
        original = getattr(s, flag)
        setattr(s, flag, not original)
        await s._maybe_trigger_user_turn_stopped()
        stop.assert_not_awaited()
        setattr(s, flag, original)
    await s._maybe_trigger_user_turn_stopped()
    stop.assert_awaited_once()


def test_incomplete_speech_does_not_accelerate_the_endpoint():
    from app.agent.dictation import pause_for
    from app.agent.order_replies import complete_order_phrase

    assert pause_for("नहीं,", quiet=0.6) == pytest.approx(0.4)
    for phrase in ["नहीं नहीं, रुको", "हाँ मगर पहले", "मेरा address है", "confirm मत करो",
                   "धन्यवाद, एक सवाल", "नहीं, Saturday को", "order confirm कर दो?"]:
        assert not complete_order_phrase(phrase)


@pytest.mark.parametrize("text,wait", [
    ("क्या? फिर से बोलिए", 0.55), ("फिर से बोलिए.", 0.55),
    ("फिर से बोलिए, आवाज़ साफ़ नहीं आई.", 0),
    ("Thursday को मैं घर पर नहीं हूं.", 0.6),
    ("Thursday को कोई घर पर नहीं है. Saturday को भेज दो.", 0),
])
def test_continuation_pause_uses_elapsed_silence(text, wait):
    from app.agent.dictation import pause_for

    assert pause_for(text, quiet=0.5) == pytest.approx(wait)
    assert pause_for(text, quiet=1.2) == 0


def test_introduction_allows_a_question_before_order_readout():
    from app.agent.dictation import pause_for

    intro = "हां, मैं राहुल बोल रहा हूं."
    assert pause_for(intro, quiet=1.2) == pytest.approx(0.3)
    assert pause_for(intro + " बताइए, कैसे मदद कर सकती हैं?", quiet=0.3) == 0
    assert pause_for("मैं order cancel करना चाहता हूं.") == 0


@pytest.mark.parametrize("phrase", ["धन्यवाद.", "ठीक है, धन्यवाद.", "Thank you."])
def test_compound_thanks_allows_a_pause_before_farewell(phrase):
    from app.agent.order_replies import unfinished_thanks

    assert unfinished_thanks(phrase)
    assert not unfinished_thanks(phrase + " फिर मिलेंगे.")


def test_stock_order_recognizes_short_answers_and_keeps_interruption_guard():
    from app.agents.templates import demo_agent_config

    config = demo_agent_config().turn_taking
    _, _, vad = build_turn_params(config, order_call=True)
    assert vad.start_secs == 0.1
    assert vad.stop_secs == 0.2
    assert config.interruption_min_words == 2
    assert TurnTakingConfig().vad_start_secs == 0.2


async def test_bare_thanks_still_has_time_for_a_goodbye_after_1200ms(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from app.agents import turns

    s = turns.OrderTurnStopStrategy(turn_analyzer=Mock(), auto=True)
    s._silence_start = turns.time.monotonic() - 1.20
    s._parts = ["धन्यवाद!"]
    manager = Mock()
    monkeypatch.setattr(s, "_task_manager", manager)
    stop = AsyncMock()
    monkeypatch.setattr(TurnAnalyzerUserTurnStopStrategy, "trigger_user_turn_stopped", stop)
    await s.trigger_user_turn_stopped()
    stop.assert_not_awaited()
    manager.create_task.assert_called_once()
    manager.create_task.call_args.args[0].close()


def test_punctuation_after_a_locality_is_not_a_complete_address():
    from app.agent.dictation import pause_for

    assert pause_for("मेरा नया पता है Green Park.", quiet=0.45) == pytest.approx(0.8)
    assert pause_for("मेरा नया पता है Green Park.", quiet=1.4) == 0
    assert pause_for("मेरा नया पता है Green Park. पुणे, PIN code 411045.", quiet=0.45) == 0


async def test_very_short_answer_counts_fallback_wait_only_without_a_vad_stop(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from pipecat.frames.frames import TranscriptionFrame, VADUserStartedSpeakingFrame

    from app.agents.turns import OrderTurnStopStrategy

    s = OrderTurnStopStrategy(turn_analyzer=Mock(), auto=True)
    monkeypatch.setattr(TurnAnalyzerUserTurnStopStrategy, "process_frame", AsyncMock())
    await s.process_frame(TranscriptionFrame("हां,", "user", ""))
    assert s._silence_start is not None
    assert not s._vad_stopped
    await s.process_frame(VADUserStartedSpeakingFrame())
    assert s._silence_start is None
    s._vad_stopped = True
    s._silence_start = 1.0
    await s.process_frame(TranscriptionFrame("बोलिए", "user", ""))
    assert s._silence_start == 1.0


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


def test_order_callers_can_finish_an_introduction_or_reiterate_a_dispute():
    from app.agent.dictation import pause_for

    assert pause_for("जी हां, राहुल बोल रहा हूं.", quiet=0.8) == pytest.approx(0.7)
    assert pause_for("जी हां, राहुल बोल रहा हूं. मेरा order कहां है?") == 0
    for dispute in ("फिर भी मैंने कोई order नहीं किया था.", "कृपया ध्यान रखें कि मैंने कुछ मंगाया नहीं था।"):
        assert pause_for(dispute, quiet=0.4) == pytest.approx(1.1)
        assert pause_for(dispute, quiet=1.6) == 0
        assert pause_for(dispute + " धन्यवाद।") == 0
        assert pause_for(dispute + " रुकिए, order confirm कर दो.") == 0
    assert pause_for("रुको, मैंने order नहीं किया है.") == 0


@pytest.mark.parametrize("ack", ["जी हां, बिल्कुल वही है.", "हाँ,", "जी, यही है।", "Yes, that's the one."])
def test_short_readback_answers_leave_room_for_an_order_decision(ack):
    from app.agent.dictation import complete_readback_confirmation, pause_for

    assert pause_for(ack, after_address=True, quiet=1.7) == pytest.approx(0.4)
    assert pause_for(ack, after_address=False, quiet=1.7) == 0
    assert not complete_readback_confirmation(ack)
    assert pause_for(ack + " अब order confirm कर दीजिए.", after_address=True) == 0
    assert pause_for(ack + " लेकिन order confirm मत करो.", after_address=True) == 0
    assert not complete_readback_confirmation(ack + " लेकिन order confirm मत करो.")


@pytest.mark.parametrize("courtesy", [
    "Thank you, आप भी अपना ध्यान रखें.",
    "शुक्रिया रिया जी, आपने बहुत मदद की.",
    "Thanks for taking the time to help me with this.",
])
def test_longer_thanks_can_continue_in_another_language(courtesy):
    from app.agent.order_replies import unfinished_thanks

    assert unfinished_thanks(courtesy)
    assert not unfinished_thanks(courtesy + " Goodbye!")
    assert not unfinished_thanks(courtesy + " लेकिन delivery कैसे बदलूं?")
    assert not unfinished_thanks(courtesy + " Please cancel my order.")


@pytest.mark.parametrize("request_text", ["हाँ confirm कर दो", "Saturday को भेज दो", "order cancel कर दीजिए"])
async def test_explicit_interim_only_starts_held_inference(monkeypatch, request_text):
    from unittest.mock import AsyncMock, Mock

    from pipecat.frames.frames import InterimTranscriptionFrame, VADUserStartedSpeakingFrame
    from app.agents.turns import OrderTurnStopStrategy

    s = OrderTurnStopStrategy(turn_analyzer=Mock(), auto=True)
    start, cancel, stop = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(s, "trigger_user_turn_inference_triggered", start)
    monkeypatch.setattr(s, "trigger_user_turn_speculation_cancelled", cancel)
    monkeypatch.setattr(s, "trigger_user_turn_stopped", stop)
    await s.process_frame(VADUserStartedSpeakingFrame())
    for phrase in ["हाँ", "मेरा पता", request_text, request_text]:
        await s.process_frame(InterimTranscriptionFrame(phrase, "user", ""))
    start.assert_awaited_once()
    assert start.await_args.kwargs["speculation"].text == request_text
    await s.process_frame(InterimTranscriptionFrame(request_text + " नहीं रुको", "user", ""))
    cancel.assert_awaited_once()
    assert s._speculation is None
    stop.assert_not_awaited()


def test_repeated_dispute_allows_time_for_the_next_request():
    from app.agent.dictation import pause_for

    assert pause_for("धन्यवाद. लेकिन मैंने कोई order दिया ही नहीं है.", quiet=0.7) == pytest.approx(0.8)
    assert pause_for("धन्यवाद. लेकिन मैंने कोई order दिया ही नहीं है. कृपया इसे ध्यान में रखें.") == 0


@pytest.mark.parametrize("goodbye", ["अलविदा.", "ठीक है, अलविदा।", "Bye!"])
@pytest.mark.parametrize("quiet,held", [(0.3, True), (1.2, True), (1.6, False)])
async def test_bare_goodbye_leaves_time_for_a_trailing_thanks(monkeypatch, goodbye, quiet, held):
    from unittest.mock import AsyncMock, Mock

    from app.agents import turns

    s = turns.OrderTurnStopStrategy(turn_analyzer=Mock(), auto=True)
    s._silence_start = turns.time.monotonic() - quiet
    s._parts = [goodbye]
    manager = Mock()
    monkeypatch.setattr(s, "_task_manager", manager)
    stop = AsyncMock()
    monkeypatch.setattr(TurnAnalyzerUserTurnStopStrategy, "trigger_user_turn_stopped", stop)
    await s.trigger_user_turn_stopped()
    assert manager.create_task.called is held
    assert stop.await_count == (0 if held else 1)
    if held:
        manager.create_task.call_args.args[0].close()


def test_complete_farewell_is_not_a_bare_goodbye():
    from app.agent.order_replies import bare_goodbye

    for text in ("अलविदा, धन्यवाद!", "धन्यवाद, अलविदा।", "अलविदा, order cancel कर दो", "नमस्ते", "बाय the way"):
        assert not bare_goodbye(text)
