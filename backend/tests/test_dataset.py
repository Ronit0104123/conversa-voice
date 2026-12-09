import io
import json
import uuid
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from httpx import ASGITransport, AsyncClient

from app.quality.dataset import dir_sink, endpoint_examples, model_window, summary, transcript_examples, write_asr, write_smart_turn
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


def test_the_window_is_what_smart_turn_heard():
    turn = REAL["turns"][1]
    assert model_window(turn, 21.064) == [round(turn["speech"][0][0] - 0.5, 3), 21.064]
    long_turn = {"speech": [[2.0, 14.0]]}
    assert model_window(long_turn, 14.3) == [6.3, 14.3]  # at most the last 8 s
    # Newer logs know when the judged audio ended (the VAD stop), a little
    # before the verdict came out.
    timed = {"speech": [[2.0, 3.0]], "predictions": [{"at": 3.26, "complete": True, "p": 0.9, "heard_until": 3.2}]}
    assert model_window(timed, 3.26) == [1.5, 3.2]


def test_calls_not_on_the_recording_clock_give_no_examples():
    call = real_call(labels=[(1, "cut_off", "incomplete")])
    call["turn_log"] = {k: v for k, v in REAL.items() if k != "clock"}
    assert endpoint_examples(call, include_auto=True) == [] and transcript_examples(call) == []


def test_a_reviewed_cut_off_is_a_not_finished_example():
    (ex,) = endpoint_examples(real_call(labels=[(1, "cut_off", "incomplete")]))
    assert ex["endpoint_bool"] is False and ex["source"] == "review" and ex["flag"] == "cut_off"
    assert ex["decision_at"] == 21.064 and ex["window"][1] == 21.064
    # "can't tell" is no example at all
    assert endpoint_examples(real_call(labels=[(1, "cut_off", "unsure")])) == []


def test_auto_examples_are_decisions_the_call_confirmed():
    examples = endpoint_examples(real_call(), include_auto=True)
    # Turn 0: "done" and the agent answered, nobody resumed. Turn 1 was flagged
    # (the review's to label). Turn 2: "not done" at the mid-sentence pause and
    # the caller went on; its final "done" got no reply before the hang-up.
    assert [(e["turn"], e["decision_at"], e["endpoint_bool"], e["source"]) for e in examples] == [
        (0, 7.833, True, "auto"),
        (2, 23.399, False, "auto"),
    ]


def test_transcript_examples_from_corrections_and_confirmations():
    log = {
        "turns": [
            {"index": 0, "speech": [[1.0, 3.0]], "end": 3.3, "ended_by": "model", "predictions": [], "text": "pin code 4 0 0 0 1 7"},
            {"index": 1, "speech": [[6.0, 7.5]], "end": 7.8, "ended_by": "model", "predictions": [], "text": "nahi maine kaha 400070"},
            {"index": 2, "speech": [[10.0, 11.0]], "end": 11.3, "ended_by": "model", "predictions": [], "text": ""},
        ],
        "agent_speech": [],
    }
    log["clock"] = "recording"
    call = {"id": "c2", "turn_log": log, "flags": flag_call(log)}
    assert {(f["turn"], f["type"]) for f in call["flags"]} == {(0, "caller_correction"), (2, "missed_speech")}
    call["labels"] = [make_label(call, 0, "caller_correction", "corrected", "pin code 400070"), make_label(call, 2, "missed_speech", "dismissed")]
    (ex,) = transcript_examples(call)
    assert ex["text"] == "pin code 400070" and ex["heard"] == "pin code 4 0 0 0 1 7" and ex["source"] == "corrected"
    assert ex["window"] == [0.7, 3.3]
    call["labels"] = [make_label(call, 0, "caller_correction", "dismissed")]
    (ex,) = transcript_examples(call)
    assert ex["text"] == ex["heard"] == "pin code 4 0 0 0 1 7" and ex["source"] == "confirmed"


def test_writing_a_smart_turn_audiofolder(rec_dir, tmp_path):
    write_recording(rec_dir, "c1")
    out = tmp_path / "out"
    examples = endpoint_examples(real_call(labels=[(1, "cut_off", "incomplete")]), include_auto=True)
    examples.append({**examples[0], "call_id": "no-audio"})
    result = write_smart_turn(examples, dir_sink(out))
    assert result == {"examples": 3, "by_source": {"review": 1, "auto": 2}, "skipped_no_audio": 1}

    rows = [json.loads(line) for line in (out / "metadata.jsonl").read_text().splitlines()]
    review = next(r for r in rows if r["source"] == "review")
    assert review["endpoint_bool"] is False and review["language"] == "hin" and review["turn"] == 1
    audio, rate = sf.read(out / review["file_name"])
    start, end = model_window(REAL["turns"][1], 21.064)
    assert rate == RATE and audio.ndim == 1 and abs(len(audio) / RATE - (end - start)) < 0.01
    assert abs(audio[0] - start / 30.0 * 0.9) < 0.01  # the caller track, cut where it should be
    assert (out / "README.md").read_text().startswith("# Smart Turn")


def test_writing_an_asr_audiofolder(rec_dir, tmp_path):
    write_recording(rec_dir, "c3")
    ex = {"call_id": "c3", "agent_id": None, "agent_version": None, "turn": 0, "window": [0.7, 3.3], "text": "pin code 400070", "heard": "x", "source": "corrected", "flag": "caller_correction"}
    files = {}
    result = write_asr([ex], files.__setitem__)
    assert result["examples"] == 1
    (row,) = [json.loads(line) for line in files["metadata.jsonl"].decode().splitlines()]
    assert row["text"] == "pin code 400070" and row["file_name"] in files


def test_summary_counts_without_audio():
    s = summary([real_call(labels=[(1, "cut_off", "incomplete")]), {"id": "x"}])
    assert s == {"smart_turn": {"review": 1, "complete": 0, "incomplete": 1}, "asr": {"cases": 0, "corrected": 0}}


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
    call = real_call(call_id, labels=[(1, "cut_off", "incomplete")])
    await CallRepo.create(call_id, agent_id=agent_id, agent_version=2, turn_log=REAL, flags=call["flags"], labels=call["labels"], recording={"file": f"{call_id}.flac"})
    write_recording(rec_dir, call_id)

    s = (await client.get("/api/datasets", params={"agent_id": agent_id})).json()
    assert s["smart_turn"] == {"review": 1, "complete": 0, "incomplete": 1}

    r = await client.get("/api/datasets/smart-turn.zip", params={"agent_id": agent_id})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert f"conversa-smart-turn-{agent_id}-" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert len([n for n in z.namelist() if n.endswith(".flac")]) == 1

    r = await client.get("/api/datasets/smart-turn.zip", params={"agent_id": agent_id, "include_auto": "true"})
    rows = zipfile.ZipFile(io.BytesIO(r.content)).read("metadata.jsonl").decode().splitlines()
    assert sorted(json.loads(x)["source"] for x in rows) == ["auto", "auto", "review"]

    r = await client.get("/api/datasets/asr.zip", params={"agent_id": agent_id})
    assert zipfile.ZipFile(io.BytesIO(r.content)).read("metadata.jsonl") == b""
    assert (await client.get("/api/datasets/other.zip")).status_code == 422
