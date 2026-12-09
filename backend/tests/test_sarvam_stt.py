"""The pre-roll: the audio before speech_start is sent again after it."""
import base64
import json

from pipecat.frames.frames import VADUserStartedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection

from app.agent.sarvam_stt import PrerollSarvamSTTService


def service(monkeypatch, preroll_ms=100):
    stt = PrerollSarvamSTTService(api_key="test", endpointing="manual", preroll_ms=preroll_ms)
    sent = []

    async def send_json(message):
        sent.append(message)

    async def send_chunk(_self, chunk):
        sent.append({"event": "audio_input", "live": len(chunk)})

    monkeypatch.setattr(stt, "_send_json", send_json)
    monkeypatch.setattr(PrerollSarvamSTTService.__mro__[1], "_send_audio_chunk", send_chunk)
    monkeypatch.setattr(stt, "_chunk_size_bytes", lambda: 1600)
    monkeypatch.setattr(type(stt), "sample_rate", property(lambda _s: 16000))
    return stt, sent


async def test_keeps_only_the_last_preroll(monkeypatch):
    stt, _ = service(monkeypatch, preroll_ms=100)  # 100 ms at 16 kHz = 3200 bytes
    for i in range(5):
        await stt._send_audio_chunk(bytes([i]) * 1600)
    assert bytes(stt._recent) == bytes([3]) * 1600 + bytes([4]) * 1600


async def test_replays_after_speech_start(monkeypatch):
    stt, sent = service(monkeypatch, preroll_ms=100)
    for i in range(3):
        await stt._send_audio_chunk(bytes([i]) * 1600)
    sent.clear()
    await stt._replay_preroll()
    replayed = [base64.b64decode(m["audio"]) for m in sent]
    assert replayed == [bytes([1]) * 1600, bytes([2]) * 1600]
    assert stt._recent == bytearray()  # sent once, not again on the next start
    json.dumps(sent)  # plain JSON messages


async def test_no_replay_without_audio(monkeypatch):
    stt, sent = service(monkeypatch)
    calls = []

    async def replay():
        calls.append(1)

    async def parent(_self, frame, direction):
        pass

    monkeypatch.setattr(stt, "_replay_preroll", replay)
    monkeypatch.setattr(PrerollSarvamSTTService.__mro__[1], "process_frame", parent)
    await stt.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
    assert calls == []
    stt._recent += b"\x00" * 10
    await stt.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
    assert calls == [1]
