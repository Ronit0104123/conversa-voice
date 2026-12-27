import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pipecat.frames.frames import InterruptionFrame, TTSAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.azure.tts import AzureTTSService
from pipecat.services.tts_service import TTSService

from app.agent.azure_tts import WarmAzureTTSService


class FakeSynthesizer:
    """Azure's SpeechSynthesizer: a request fires its audio event, then completes.

    As with Azure, the request can return before its completed event fires.
    """

    def __init__(self, service=None):
        self.service, self.requests, self.stops = service, [], 0
        self.completed_delay: float | None = 0.0  # None: the completed event never comes

    def speak_ssml_async(self, ssml):
        self.requests.append(ssml)
        event = SimpleNamespace(result=SimpleNamespace(audio_data=b"\0\0" * 480))
        self.service._handle_synthesizing(event)  # what Azure's thread does mid-request
        if self.completed_delay is not None:
            done = SimpleNamespace(result=None)
            asyncio.get_running_loop().call_later(self.completed_delay, self.service._handle_completed, done)
        return SimpleNamespace(get=lambda: None)

    def stop_speaking_async(self):
        self.stops += 1
        return SimpleNamespace(get=lambda: None)


@pytest.fixture
def tts(monkeypatch):
    service = WarmAzureTTSService(
        api_key="k", region="centralindia", settings=AzureTTSService.Settings(voice="hi-IN-SwaraNeural", language="hi-IN")
    )
    service._speech_synthesizer = FakeSynthesizer(service)
    service.create_task = lambda coro, name=None: asyncio.get_running_loop().create_task(coro)
    service.stop_all_metrics = AsyncMock()
    played = []
    monkeypatch.setattr(AzureTTSService, "_handle_synthesizing", lambda self, evt: played.append(evt.result.audio_data))
    service.played = played
    return service


async def test_the_warm_up_is_silent_and_uses_the_agents_voice(tts):
    tts._warm_up()
    await tts._wait_for_warm_up()
    (ssml,) = tts._speech_synthesizer.requests
    assert "<break time='50ms'/>" in ssml and "hi-IN-SwaraNeural" in ssml and "xml:lang='hi-IN'" in ssml
    assert tts.played == []  # its audio never reaches the call
    assert tts._warming is None and not tts._muted
    tts._handle_synthesizing(SimpleNamespace(result=SimpleNamespace(audio_data=b"x")))
    assert tts.played == [b"x"]  # a real reply's audio does


async def test_a_reply_waits_for_the_warm_up(tts, monkeypatch):
    order = []

    async def slow_warm():
        await asyncio.sleep(0.05)
        order.append("warmed")

    async def azure_run_tts(self, text, context_id):
        order.append(("synthesizing", self._synthesizing))
        yield "audio"

    monkeypatch.setattr(AzureTTSService, "run_tts", azure_run_tts)
    tts._warming = asyncio.get_running_loop().create_task(slow_warm())
    frames = [f async for f in tts.run_tts("नमस्ते", "ctx")]
    assert frames == ["audio"] and order == ["warmed", ("synthesizing", True)]
    assert not tts._synthesizing


async def test_the_caller_starting_to_talk_keeps_the_connection(tts, monkeypatch):
    base = AsyncMock()
    monkeypatch.setattr(TTSService, "_handle_interruption", base)
    azure_stop = AsyncMock()
    monkeypatch.setattr(AzureTTSService, "_handle_interruption", azure_stop)
    tts._audio_queue.put_nowait(b"stale")

    await tts._handle_interruption(InterruptionFrame(), FrameDirection.DOWNSTREAM)
    assert base.await_count == 1 and azure_stop.await_count == 0  # Azure's stop_speaking isn't called
    assert tts._audio_queue.empty() and tts._warming is None


async def test_a_barge_in_stops_azure_and_warms_a_new_connection(tts, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(TTSService, "_handle_interruption", AsyncMock())
    old = tts._speech_synthesizer = Mock()
    replacement = FakeSynthesizer(tts)
    monkeypatch.setattr(tts, "_use_uncompressed_audio", lambda: setattr(tts, "_speech_synthesizer", replacement))
    tts._synthesizing = True
    await tts._handle_interruption(InterruptionFrame(), FrameDirection.DOWNSTREAM)
    old.stop_speaking_async.assert_called_once()
    old.stop_speaking_async.return_value.get.assert_not_called()
    old.synthesis_completed.disconnect_all.assert_called_once()
    await tts._wait_for_warm_up()
    assert ["<break" in r for r in tts._speech_synthesizer.requests] == [True]


async def test_a_failed_warm_up_doesnt_break_the_call(tts):
    def broken(ssml):
        raise RuntimeError("no network")

    tts._speech_synthesizer.speak_ssml_async = broken
    tts._warm_up()
    await tts._wait_for_warm_up()
    assert tts._warming is None and not tts._muted


async def test_the_warm_ups_late_completed_event_doesnt_end_the_next_reply(tts, monkeypatch):
    ended = []
    monkeypatch.setattr(AzureTTSService, "_handle_completed", lambda self, evt: ended.append(evt))
    tts._speech_synthesizer.completed_delay = 0.05  # the request returns 50 ms before its completed event
    tts._warm_up()
    await tts._wait_for_warm_up()
    await asyncio.sleep(0.1)
    assert ended == [] and not tts._muted  # the warm-up's event was dropped, not taken as the greeting's end
    tts._handle_completed(SimpleNamespace(result=None))
    assert len(ended) == 1  # a real reply's completion still goes through


async def test_a_warm_up_whose_completed_event_never_comes_still_ends(tts, monkeypatch):
    monkeypatch.setattr("app.agent.azure_tts.WARM_UP_END_TIMEOUT_SECS", 0.05)
    monkeypatch.setattr(tts, "_replace_synthesizer", lambda: None)
    tts._speech_synthesizer.completed_delay = None
    tts._warm_up()
    await tts._wait_for_warm_up()
    assert tts._warming is None and not tts._muted


async def test_a_reply_waiting_for_a_slow_warm_up_keeps_its_audio_context(tts, monkeypatch):
    monkeypatch.setattr("app.agent.azure_tts.WARM_UP_KEEPALIVE_SECS", 0.01)
    refreshed = []
    tts._refresh_audio_context = refreshed.append
    tts._warming = asyncio.get_running_loop().create_task(asyncio.sleep(0.05))
    await tts._wait_for_warm_up("ctx")
    assert len(refreshed) >= 3 and set(refreshed) == {"ctx"}  # Pipecat would close it after 3 s of nothing


def test_the_synthesizer_asks_azure_for_uncompressed_audio(tts):
    from azure.cognitiveservices.speech import PropertyId, SpeechConfig

    tts._speech_config = SpeechConfig(subscription="k", region="centralindia")
    before = tts._speech_synthesizer
    tts._use_uncompressed_audio()
    assert tts._speech_config.get_property(PropertyId.SpeechServiceConnection_SynthEnableCompressedAudioTransmission) == "false"
    assert tts._speech_synthesizer is not before


@pytest.mark.parametrize("stop_fails", [False, True])
async def test_shutdown_detaches_all_callbacks_even_if_stop_fails(tts, monkeypatch, stop_fails):
    from unittest.mock import Mock

    monkeypatch.setattr(AzureTTSService, "cleanup", AsyncMock())
    synth = tts._speech_synthesizer = Mock()
    if stop_fails:
        synth.stop_speaking_async.return_value.get.side_effect = RuntimeError("already stopped")
    await tts.cleanup()
    await tts.cleanup()
    assert tts._speech_synthesizer is None
    synth.stop_speaking_async.return_value.get.assert_called_once()
    for signal in (synth.synthesizing, synth.synthesis_completed, synth.synthesis_canceled, synth.synthesis_word_boundary):
        signal.disconnect_all.assert_called_once()


@pytest.mark.parametrize("responses,expected", [
    ([[], ["audio"]], ["audio"]),
    ([[], []], []),
    ([["partial"]], ["partial"]),
])
async def test_empty_synthesis_retries_once_without_repeating_audio(tts, monkeypatch, responses, expected):
    refreshed = []
    tts._refresh_audio_context = refreshed.append

    async def run(self, text, context_id):
        for chunk in responses.pop(0):
            yield chunk

    monkeypatch.setattr(AzureTTSService, "run_tts", run)
    frames = [f async for f in tts.run_tts("hello", "ctx")]
    if expected:
        assert frames == expected
    else:
        assert len(frames) == 1 and "no audio" in frames[0].error
    assert not responses
    assert refreshed == ([] if expected == ["partial"] else ["ctx"])


async def test_stalled_first_audio_reconnects_and_retries(tts, monkeypatch):
    from unittest.mock import Mock

    reset = Mock()
    monkeypatch.setattr(tts, "_replace_synthesizer", reset)
    monkeypatch.setattr("app.agent.azure_tts.AUDIO_IDLE_TIMEOUT_SECS", 0.02)
    tts._refresh_audio_context = Mock()

    async def run(self, text, context_id):
        if not reset.called:
            await asyncio.Event().wait()
        yield "audio"

    monkeypatch.setattr(AzureTTSService, "run_tts", run)
    assert [f async for f in tts.run_tts("hello", "ctx")] == ["audio"]
    reset.assert_called_once()


async def test_stalled_partial_audio_is_never_replayed(tts, monkeypatch):
    from unittest.mock import Mock

    reset = Mock()
    monkeypatch.setattr(tts, "_replace_synthesizer", reset)
    monkeypatch.setattr("app.agent.azure_tts.AUDIO_IDLE_TIMEOUT_SECS", 0.02)

    async def run(self, text, context_id):
        yield "first"
        await asyncio.Event().wait()

    monkeypatch.setattr(AzureTTSService, "run_tts", run)
    frames = [f async for f in tts.run_tts("hello", "ctx")]
    assert len(frames) == 2 and frames[0] == "first" and "partial audio" in frames[1].error
    reset.assert_called_once()


def test_swara_reduces_only_initial_padding_with_provider_timestamps(tts):
    from xml.etree import ElementTree

    text = "नमस्ते, A & B <test>"
    original = AzureTTSService._construct_ssml(tts, text)
    first = tts._construct_ssml(text)
    root = ElementTree.fromstring(first)
    leading = root.findall(".//{http://www.w3.org/2001/mstts}silence[@type='Leading-exact']")
    assert len(leading) == 1 and leading[0].attrib["value"] == "5ms"
    assert first.replace("<mstts:silence type='Leading-exact' value='5ms' />", "") == original
    tts._current_sentence_base_offset = 2.0
    assert tts._construct_ssml(text) == original
    assert "Leading-exact" not in tts._warm_up_ssml()
    tts._reset_state()
    assert tts._construct_ssml(text) == first


def test_other_voices_keep_default_spacing(tts):
    tts._settings.voice = "en-US-JennyNeural"
    assert tts._construct_ssml("Hello") == AzureTTSService._construct_ssml(tts, "Hello")


def _pcm(*parts):
    """(milliseconds, level) runs of 16-bit mono audio at 8 kHz."""
    return b"".join(int(level).to_bytes(2, "little", signed=True) * (8 * ms) for ms, level in parts)


async def _spoken(tts, monkeypatch, context_id, *chunks):
    async def azure_run_tts(self, text, context_id):
        for chunk in chunks:
            yield TTSAudioRawFrame(audio=chunk, sample_rate=8000, num_channels=1, context_id=context_id)

    monkeypatch.setattr(AzureTTSService, "run_tts", azure_run_tts)
    return [f async for f in tts.run_tts("नमस्ते", context_id)]


async def test_the_silence_before_a_reply_is_cut(tts, monkeypatch):
    tts._cumulative_audio_offset = 1.0
    frames = await _spoken(tts, monkeypatch, "a", _pcm((100, 0)), _pcm((50, 3), (20, 4000)), _pcm((40, 0)))
    # 30 ms of the silence is kept; a pause after the first sound is untouched.
    assert b"".join(f.audio for f in frames) == _pcm((30, 3), (20, 4000), (40, 0))
    assert [f.num_frames for f in frames] == [400, 320]
    assert tts._cumulative_audio_offset == pytest.approx(0.88)  # 120 ms fewer were played


async def test_only_a_replys_first_clip_is_cut(tts, monkeypatch):
    clip = _pcm((100, 0), (20, -4000))
    first = await _spoken(tts, monkeypatch, "a", clip)
    second = await _spoken(tts, monkeypatch, "a", clip)  # the next sentence: its pause stays
    next_reply = await _spoken(tts, monkeypatch, "b", clip)
    assert [len(f.audio) for f in first] == [len(next_reply[0].audio)] == [len(_pcm((30, 0), (20, 1)))]
    assert [f.audio for f in second] == [clip]


async def test_a_long_silence_is_not_all_cut(tts, monkeypatch):
    frames = await _spoken(tts, monkeypatch, "a", *[_pcm((100, 0))] * 8)
    played = sum(len(f.audio) for f in frames) // 16  # ms
    assert 300 <= played < 500  # at most LEAD_MAX_TRIM_SECS of the 800 ms goes


async def test_a_tight_line_loses_azures_trailing_silence(tts, monkeypatch):
    tts.keep_tight("नमस्ते")
    frames = await _spoken(tts, monkeypatch, "a", _pcm((20, 4000), (100, 0)), _pcm((20, 4000), (300, 0)), _pcm((900, 0)))
    # The pause between sounds stays; 120 ms of the 1.2 s at the end is played.
    assert b"".join(f.audio for f in frames) == _pcm((20, 4000), (100, 0), (20, 4000), (120, 0))


async def test_other_lines_keep_their_trailing_silence(tts, monkeypatch):
    frames = await _spoken(tts, monkeypatch, "a", _pcm((20, 4000), (900, 0)))
    assert b"".join(f.audio for f in frames) == _pcm((20, 4000), (900, 0))


async def test_reconnecting_during_a_stall_keeps_prepared_clips(tts, monkeypatch):
    from unittest.mock import Mock
    from app.agent.prepared_speech import PreparedSynthesizer

    live, spare, replacement = Mock(), Mock(), Mock()
    prepared = PreparedSynthesizer(live, spare, {}, 8000)
    tts._speech_synthesizer = prepared
    monkeypatch.setattr(tts, "_use_uncompressed_audio", lambda: setattr(tts, "_speech_synthesizer", replacement))
    tts._replace_synthesizer()
    assert tts._speech_synthesizer is prepared and prepared.live is replacement
    live.stop_speaking_async.assert_called_once()
    spare.stop_speaking_async.assert_not_called()
