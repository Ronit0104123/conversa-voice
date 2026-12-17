import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pipecat.frames.frames import InterruptionFrame, TTSAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.azure.tts import AzureTTSService
from pipecat.services.tts_service import TTSService

from app.agent.azure_tts import WarmAzureTTSService
from app.agent.prepared_speech import PreparedSynthesizer, SpeechMemory


class Signal:
    def connect(self, fn):
        self.fn = fn

    def disconnect_all(self):
        self.fn = None


class Synth:
    def __init__(self):
        self.requests, self.stops = [], 0
        for name in ("synthesis_started", "synthesizing", "synthesis_word_boundary", "synthesis_completed", "synthesis_canceled"):
            setattr(self, name, Signal())

    def speak_ssml_async(self, ssml):
        self.requests.append(ssml)

    def stop_speaking_async(self):
        self.stops += 1
        return SimpleNamespace(get=lambda: None)


def event(result_id, audio=b""):
    return SimpleNamespace(result=SimpleNamespace(result_id=result_id, audio_data=audio, audio_duration=timedelta(seconds=1)))


async def settle():
    await asyncio.sleep(0)


def build(memory, rate=8000):
    live, spare, heard = Synth(), Synth(), []
    handlers = {kind: (lambda evt, kind=kind: heard.append((kind, evt))) for kind in ("synthesizing", "word", "completed")}
    synth = PreparedSynthesizer(live, spare, handlers, rate, memory=memory)

    async def azure(result_id, text=None):
        spare.synthesis_started.fn(event(result_id))
        spare.synthesizing.fn(event(result_id, result_id.encode()))
        spare.synthesis_word_boundary.fn(SimpleNamespace(result_id=result_id, text=text or spare.requests[-1], audio_offset=500))
        spare.synthesis_completed.fn(event(result_id))
        await settle()

    return SimpleNamespace(synth=synth, live=live, spare=spare, heard=heard, azure=azure)


@pytest.fixture
async def speech():
    return build(SpeechMemory())


def kinds(speech):
    return [kind for kind, _ in speech.heard]


async def test_a_prepared_clip_is_played_without_asking_azure_again(speech):
    speech.synth.prepare("जी")
    await speech.azure("1")
    assert speech.heard == []  # nothing is heard until it's asked for
    speech.synth.speak_ssml_async("जी")
    speech.synth.speak_ssml_async("जी")
    assert kinds(speech) == ["synthesizing", "word", "completed"] * 2 and speech.live.requests == []
    speech.synth.prepare("जी")
    assert speech.spare.requests == ["जी"]  # made once


async def test_an_unfinished_clip_is_not_played(speech):
    speech.synth.prepare("जी")
    speech.spare.synthesis_started.fn(event("1"))
    speech.spare.synthesizing.fn(event("1", b"half"))
    await settle()
    speech.synth.speak_ssml_async("जी")
    assert speech.live.requests == ["जी"] and speech.heard == []


async def test_events_go_to_the_clip_they_belong_to(speech):
    speech.synth.prepare("first")
    speech.synth.prepare("second")
    assert speech.spare.requests == ["first"]
    await speech.azure("1")
    assert speech.spare.requests == ["first", "second"]
    await speech.azure("2")
    speech.synth.speak_ssml_async("second")
    assert speech.heard[0][1].result.audio_data == b"2"


async def test_a_failed_clip_is_forgotten(speech):
    speech.synth.prepare("broken")
    speech.spare.synthesis_started.fn(event("1"))
    speech.spare.synthesis_canceled.fn(event("1"))
    await settle()
    speech.synth.speak_ssml_async("broken")
    assert speech.live.requests == ["broken"]


async def test_the_next_call_hears_what_this_one_made_at_its_own_sample_rate():
    memory = SpeechMemory()
    first, second, phone = build(memory, 24000), build(memory, 24000), build(memory, 8000)
    first.synth.prepare("जी")
    await first.azure("1")
    second.synth.speak_ssml_async("जी")
    phone.synth.speak_ssml_async("जी")
    assert second.live.requests == [] and phone.live.requests == ["जी"]


async def test_the_memory_drops_what_was_used_longest_ago():
    memory = SpeechMemory(limit=2)
    memory.put((1, "a"), [])
    memory.put((1, "b"), [])
    memory.get((1, "a"))
    memory.put((1, "c"), [])
    assert memory.get((1, "b")) is None and memory.get((1, "a")) == []


def service(speech):
    tts = WarmAzureTTSService(api_key="k", region="centralindia", settings=AzureTTSService.Settings(voice="hi-IN-SwaraNeural"))
    tts._speech_synthesizer = speech.synth
    return tts


async def test_a_barge_in_on_a_clip_leaves_azure_alone(speech, monkeypatch):
    base, azure_stop = AsyncMock(), AsyncMock()
    monkeypatch.setattr(TTSService, "_handle_interruption", base)
    monkeypatch.setattr(AzureTTSService, "_handle_interruption", azure_stop)
    tts = service(speech)
    tts._synthesizing, tts.stop_all_metrics = True, AsyncMock()
    speech.synth.prepare("जी")
    await speech.azure("1")
    speech.synth.speak_ssml_async("जी")
    await tts._handle_interruption(InterruptionFrame(), FrameDirection.DOWNSTREAM)
    assert azure_stop.await_count == 0 and base.await_count == 1


async def test_only_a_replys_short_opening_is_remembered(speech, monkeypatch):
    async def azure_run_tts(self, text, context_id):
        yield TTSAudioRawFrame(audio=b"\x00\x10" * 800, sample_rate=8000, num_channels=1, context_id=context_id)

    monkeypatch.setattr(AzureTTSService, "run_tts", azure_run_tts)
    tts, prepared = service(speech), []
    tts.prepare = prepared.append
    long_opening = "आपका order है एक जोड़ी running shoes और उसकी delivery कल होगी।"
    for text, context in [("ठीक है,", "one"), ("आपका order कल आएगा।", "one"), (long_opening, "two")]:
        [_ async for _ in tts.run_tts(text, context)]
    assert prepared == ["ठीक है,"]


async def test_private_readout_is_available_only_in_its_own_call():
    memory = SpeechMemory()
    first, second = build(memory), build(memory)
    tts = service(first)
    line = "Your order totals 150 rupees."
    tts.keep_readout(line)
    tts.prepare(line)
    await first.azure("readout", line)
    assert not first.heard
    ssml = tts._construct_ssml(line)
    second.synth.speak_ssml_async(ssml)
    assert second.live.requests == [ssml] and not second.heard
    first.synth.speak_ssml_async(ssml)
    assert kinds(first) == ["synthesizing", "word", "completed"]
    assert not first.live.requests


async def test_wrong_words_never_enter_the_audio_cache(speech):
    speech.synth.prepare("order confirmed")
    speech.synth.prepare("order cancelled")
    await speech.azure("1", "please hold")
    await speech.azure("2", "order cancelled")
    speech.synth.speak_ssml_async("order confirmed")
    assert speech.live.requests == ["order confirmed"] and not speech.heard
    speech.synth.speak_ssml_async("order cancelled")
    assert speech.heard[0][1].result.audio_data == b"2"


async def test_cancelled_preparation_starts_next_and_ignores_stale_completion(speech):
    speech.synth.prepare("first")
    speech.synth.prepare("second")
    speech.spare.synthesis_started.fn(event("1"))
    speech.spare.synthesis_canceled.fn(event("1"))
    await settle()
    assert speech.spare.requests == ["first", "second"]
    speech.spare.synthesis_completed.fn(event("1"))
    await speech.azure("2")
    speech.synth.speak_ssml_async("second")
    assert speech.heard[0][1].result.audio_data == b"2"
