import os
import time

import numpy as np
import pytest
import soundfile as sf
from httpx import ASGITransport, AsyncClient
from pipecat.frames.frames import InputAudioRawFrame, OutputAudioRawFrame
from pipecat.tests.utils import run_test

from app.core.call_record import CallRecord
from app.recording import retention
from app.recording.clips import encode, read_clip
from app.recording.recorder import CallRecorder, FlacWriter
from app.recording.store import recording_path


def _tone(secs: float, rate: int, freq: float = 440.0, amp: float = 0.5) -> bytes:
    t = np.arange(int(secs * rate)) / rate
    return (np.sin(2 * np.pi * freq * t) * amp * 32767).astype(np.int16).tobytes()


@pytest.fixture
def rec_dir(tmp_path, monkeypatch):
    from app.config import get_app_config

    cfg = get_app_config()
    monkeypatch.setattr("app.recording.store.get_app_config", lambda: cfg.model_copy(update={"recording": {"dir": str(tmp_path), "retention_days": 30}}))
    return tmp_path


# ── files ─────────────────────────────────────────────────────────────────────

def test_recording_path_rejects_unsafe_ids(rec_dir):
    assert recording_path("abc-123_x") == rec_dir / "abc-123_x.flac"
    for bad in ("../etc/passwd", "a/b", "", "x" * 200, None):
        assert recording_path(bad) is None


def test_flac_writer_keeps_caller_left_and_agent_right(tmp_path):
    path = tmp_path / "c.flac"
    writer = FlacWriter(path, 16000)
    writer.write(_tone(1.0, 16000), b"\x00\x00" * 16000)  # caller speaks
    writer.write(b"\x00\x00" * 8000, _tone(0.5, 16000))  # then the agent
    writer.close()
    audio, rate = sf.read(path, dtype="float32")
    assert rate == 16000 and audio.shape == (24000, 2)
    assert np.abs(audio[:16000, 0]).max() > 0.4 and np.abs(audio[:16000, 1]).max() == 0
    assert np.abs(audio[16000:, 1]).max() > 0.4 and np.abs(audio[16000:, 0]).max() == 0
    assert writer.duration_secs == 1.5


def test_flac_writer_without_audio_creates_no_file(tmp_path):
    writer = FlacWriter(tmp_path / "none.flac", 16000)
    writer.write(b"", b"")
    writer.close()
    assert not (tmp_path / "none.flac").exists() and writer.frames == 0


# ── the recorder in a pipeline ────────────────────────────────────────────────

async def test_recorder_writes_both_tracks_and_notes_the_file(tmp_path):
    record = CallRecord("call-1")
    path = tmp_path / "call-1.flac"
    recorder = CallRecorder(record, path, 16000)
    caller = [InputAudioRawFrame(audio=_tone(0.02, 16000), sample_rate=16000, num_channels=1) for _ in range(150)]
    agent = [OutputAudioRawFrame(audio=_tone(0.02, 24000, 220), sample_rate=24000, num_channels=1) for _ in range(100)]
    await run_test(recorder, frames_to_send=[*caller, *agent])
    recorder.finish()

    assert record.recording["file"] == "call-1.flac" and record.recording["channels"] == ["caller", "agent"]
    assert record.recording["sample_rate"] == 16000
    audio, rate = sf.read(path, dtype="float32")
    assert rate == 16000 and audio.ndim == 2
    assert 4.5 <= len(audio) / rate <= 5.5  # 3 s of caller, then 2 s of agent
    assert np.abs(audio[: rate * 2, 0]).max() > 0.4  # caller on the left
    assert np.abs(audio[-rate:, 1]).max() > 0.4  # agent on the right, after the caller
    assert record.recording["sync"] == []  # no clock stamps on these frames


# ── keeping the call's clock and the file in step ─────────────────────────────

async def test_audio_clock_starts_the_clock_and_stamps_the_callers_audio():
    from app.recording.sync import CLOCK_KEY, AudioClock

    record = CallRecord("c")
    frames = [InputAudioRawFrame(audio=_tone(0.02, 16000), sample_rate=16000, num_channels=1) for _ in range(3)]
    (received, _) = await run_test(AudioClock(record), frames_to_send=frames)
    assert record.clock_started
    stamps = [f.metadata[CLOCK_KEY] for f in received if isinstance(f, InputAudioRawFrame)]
    assert len(stamps) == 3 and stamps == sorted(stamps) and stamps[0] >= 0


async def test_the_recorder_tracks_where_the_callers_audio_lands_in_the_file(tmp_path):
    from app.recording.sync import CLOCK_KEY

    def caller(clock):
        f = InputAudioRawFrame(audio=_tone(0.02, 16000), sample_rate=16000, num_channels=1)
        f.metadata[CLOCK_KEY] = round(clock, 3)
        return f

    from pipecat.tests.utils import SleepFrame

    record = CallRecord("c")
    recorder = CallRecorder(record, tmp_path / "c.flac", 16000)
    # 1 s of caller; then the frames reach the recorder half a second late
    # (held up further down the pipeline), so it pads the caller's track with
    # silence it thinks was missed. Turn detection heard no gap: the next
    # frame is at 1.02 s on the clock but about 1.5 s in the file.
    first = [caller(0.02 * (i + 1)) for i in range(50)]
    then = [caller(1.0 + 0.02 * (i + 1)) for i in range(50)]
    await run_test(recorder, frames_to_send=[*first, SleepFrame(sleep=0.5), *then])
    recorder.finish()
    sync = record.recording["sync"]
    assert sync[0] == [0.02, 0.0]
    assert len(sync) == 2 and sync[1][0] == 1.02 and 0.4 < sync[1][1] < 0.6  # from the first late frame


def test_clock_times_map_onto_the_file():
    from app.recording.sync import to_file, window_to_file

    sync = [[0.0, 0.0], [5.0, 0.2], [9.0, 0.45]]
    assert to_file(1.0, sync) == 1.0 and to_file(6.0, sync) == 6.2 and to_file(12.0, sync) == 12.45
    assert to_file(3.0, None) == 3.0 and to_file(3.0, []) == 3.0
    assert window_to_file([4.9, 5.1], sync) == [4.9, 5.3]


# ── clips ─────────────────────────────────────────────────────────────────────

def test_read_clip_picks_the_channel_and_resamples(tmp_path):
    path = tmp_path / "c.flac"
    writer = FlacWriter(path, 8000)  # a phone call
    writer.write(_tone(2.0, 8000) + b"\x00\x00" * 8000, b"\x00\x00" * 16000 + _tone(1.0, 8000))
    writer.close()
    caller = read_clip(path, 0.5, 1.5, "caller")
    assert caller.dtype == np.float32 and len(caller) == 16000  # 1 s at 16 kHz
    assert np.abs(caller).max() > 0.4
    assert np.abs(read_clip(path, 0.5, 1.5, "agent")).max() < 0.01
    assert np.abs(read_clip(path, 2.2, 2.8, "agent")).max() > 0.4
    assert len(read_clip(path, 2.5, 99, "both")) == 8000  # clipped at the end of the file
    wav = encode(caller, 16000)
    assert wav[:4] == b"RIFF" and len(wav) > 32000


# ── retention ─────────────────────────────────────────────────────────────────

async def test_prune_deletes_old_recordings_except_ones_worth_keeping(rec_dir, monkeypatch):
    now = time.time()
    for name, age_days in (("old", 40), ("flagged", 40), ("new", 2)):
        f = rec_dir / f"{name}.flac"
        f.write_bytes(b"x")
        os.utime(f, (now - age_days * 86400, now - age_days * 86400))

    async def keep(ids):
        assert sorted(ids) == ["flagged", "old"]  # only expired files are looked up
        return {"flagged"}

    async def no_db():
        return None

    monkeypatch.setattr(retention.CallRepo, "ids_worth_keeping", keep)
    monkeypatch.setattr(retention, "init_db", no_db)
    assert await retention.prune(now) == 1
    assert sorted(p.stem for p in rec_dir.glob("*.flac")) == ["flagged", "new"]


# ── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture
async def client(monkeypatch):
    from app.api.main import app

    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.mark.db
async def test_recording_and_clip_endpoints(client, rec_dir):
    writer = FlacWriter(rec_dir / "call-9.flac", 16000)
    writer.write(_tone(3.0, 16000), _tone(3.0, 16000, 220))
    writer.close()

    r = await client.get("/api/calls/call-9/recording")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/flac" and r.content[:4] == b"fLaC"
    r = await client.get("/api/calls/call-9/clip", params={"start": 1, "end": 2.5, "channel": "agent"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert (await client.get("/api/calls/missing/recording")).status_code == 404
    assert (await client.get("/api/calls/call-9/clip", params={"start": 2, "end": 1})).status_code == 422
    assert (await client.get("/api/calls/call-9/clip", params={"start": 0, "end": 90})).status_code == 422


async def test_recordings_need_the_admin_token_even_in_a_public_studio(client, rec_dir, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "secret")
    monkeypatch.setenv("PUBLIC_STUDIO", "1")
    assert (await client.get("/api/calls/call-9/recording")).status_code == 401
    assert (await client.get("/api/calls/call-9/clip", params={"start": 0, "end": 1})).status_code == 401


def test_agents_record_unless_turned_off(rec_dir):
    from app.agent.state import CallState
    from app.agents.schema import AgentConfig
    from app.bot import _recorder

    config = AgentConfig()
    assert config.call.record_audio is True
    assert isinstance(_recorder(config, CallState(session_id="abc"), 16000), CallRecorder)
    config.call.record_audio = False
    assert _recorder(config, CallState(session_id="abc"), 16000) is None
    assert _recorder(AgentConfig(), CallState(session_id="../x"), 16000) is None  # unsafe id: never a path
