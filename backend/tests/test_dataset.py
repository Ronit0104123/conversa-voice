import io
import json
import uuid
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from httpx import ASGITransport, AsyncClient

from app.quality.dataset import summary, transcript_examples, write_asr
from app.quality.flags import flag_call
from app.quality.labels import make_label

# A recorded call: its times are positions in the audio file.
REAL = {**json.loads((Path(__file__).parent / "fixtures" / "turn_log_address_cutoff.json").read_text()), "clock": "recording"}
RATE = 16000


def real_call(call_id="c1", labels=()):
    call = {"id": call_id, "agent_id": "a", "agent_version": 2, "turn_log": REAL, "flags": flag_call(REAL)}
    call["labels"] = [make_label(call, *args) for args in labels]
    return call


@pytest.fixture
def rec_dir(tmp_path, monkeypatch):
    from app.config import get_app_config

    cfg = get_app_config()
    monkeypatch.setattr("app.recording.store.get_app_config", lambda: cfg.model_copy(update={"recording": {"dir": str(tmp_path), "retention_days": 30}}))
    return tmp_path


def write_recording(rec_dir, call_id, secs=30.0):
    """Caller left: a ramp, so a clip's first sample says where it was cut."""
    n = int(secs * RATE)
    caller = (np.arange(n) / n * 0.9).astype(np.float32)
    agent = np.full(n, -0.25, dtype=np.float32)
    sf.write(rec_dir / f"{call_id}.flac", np.stack([caller, agent], axis=1), RATE, subtype="PCM_16")


def test_calls_not_on_the_recording_clock_give_no_examples():
    call = real_call(labels=[(1, "cut_off", "incomplete")])
    call["turn_log"] = {k: v for k, v in REAL.items() if k != "clock"}
    assert transcript_examples(call) == []


def corrected_call(call_id="c2"):
    """A call whose first turn a reviewer corrected and whose last was dismissed."""
    log = {
        "turns": [
            {"index": 0, "speech": [[1.0, 3.0]], "end": 3.3, "ended_by": "model", "predictions": [], "text": "pin code 4 0 0 0 1 7"},
            {"index": 1, "speech": [[6.0, 7.5]], "end": 7.8, "ended_by": "model", "predictions": [], "text": "nahi maine kaha 400070"},
            {"index": 2, "speech": [[10.0, 11.0]], "end": 11.3, "ended_by": "model", "predictions": [], "text": ""},
        ],
        "agent_speech": [],
        "clock": "recording",
    }
    call = {"id": call_id, "agent_id": "a", "agent_version": 1, "turn_log": log, "flags": flag_call(log)}
    call["labels"] = [make_label(call, 0, "caller_correction", "corrected", "pin code 400070"), make_label(call, 2, "missed_speech", "dismissed")]
    return call


def test_transcript_examples_from_corrections_and_confirmations():
    call = corrected_call()
    assert {(f["turn"], f["type"]) for f in call["flags"]} == {(0, "caller_correction"), (2, "missed_speech")}
    (ex,) = transcript_examples(call)
    assert ex["text"] == "pin code 400070" and ex["heard"] == "pin code 4 0 0 0 1 7" and ex["source"] == "corrected"
    assert ex["window"] == [0.7, 3.3]
    call["labels"] = [make_label(call, 0, "caller_correction", "dismissed")]
    (ex,) = transcript_examples(call)
    assert ex["text"] == ex["heard"] == "pin code 4 0 0 0 1 7" and ex["source"] == "confirmed"


def test_writing_an_asr_audiofolder(rec_dir, tmp_path):
    write_recording(rec_dir, "c3")
    ex = {"call_id": "c3", "agent_id": None, "agent_version": None, "turn": 0, "window": [0.7, 3.3], "text": "pin code 400070", "heard": "x", "source": "corrected", "flag": "caller_correction"}
    files = {}
    result = write_asr([ex], files.__setitem__)
    assert result["examples"] == 1
    (row,) = [json.loads(line) for line in files["metadata.jsonl"].decode().splitlines()]
    assert row["text"] == "pin code 400070" and row["file_name"] in files


def test_summary_counts_without_audio():
    s = summary([corrected_call(), real_call(labels=[(1, "cut_off", "incomplete")]), {"id": "x"}])
    assert s == {"asr": {"cases": 1, "corrected": 1}}


# ── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture
async def client(monkeypatch):
    from app.api.main import app
    from app.core.store import init_db

    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.mark.db
async def test_dataset_endpoints(client, rec_dir):
    from app.core.store import CallRepo

    agent_id, call_id = f"agent-{uuid.uuid4().hex[:6]}", f"call-{uuid.uuid4().hex[:8]}"
    call = corrected_call(call_id)
    await CallRepo.create(call_id, agent_id=agent_id, agent_version=1, turn_log=call["turn_log"], flags=call["flags"], labels=call["labels"], recording={"file": f"{call_id}.flac"})
    write_recording(rec_dir, call_id)

    s = (await client.get("/api/datasets", params={"agent_id": agent_id})).json()
    assert s == {"asr": {"cases": 1, "corrected": 1}}

    r = await client.get("/api/datasets/asr.zip", params={"agent_id": agent_id})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert f"conversa-asr-{agent_id}-" in r.headers["content-disposition"]
    (row,) = [json.loads(x) for x in zipfile.ZipFile(io.BytesIO(r.content)).read("metadata.jsonl").decode().splitlines()]
    assert row["text"] == "pin code 400070"
    assert (await client.get("/api/datasets/smart-turn.zip")).status_code == 422
