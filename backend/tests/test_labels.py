import json
import uuid
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.quality.flags import flag_call
from app.quality.labels import LabelError, make_label, pending, remove, tally, upsert

REAL = json.loads((Path(__file__).parent / "fixtures" / "turn_log_address_cutoff.json").read_text())


def call_with(turn_log, **extra):
    return {"id": "c1", "agent_id": "a", "agent_version": 2, "turn_log": turn_log, "flags": flag_call(turn_log), **extra}


def test_only_reviewable_flags_are_queued_with_the_moment_to_judge():
    items = pending(call_with(REAL))
    # slow_reply is a measurement, not a question for a person.
    assert [i["flag"]["type"] for i in items] == ["cut_off"]
    (item,) = items
    assert item["decision_at"] == 21.064 and item["answers"] == ["complete", "incomplete", "unsure"]
    assert item["text"] and item["speech_start"] == REAL["turns"][1]["speech"][0][0]


def test_an_endpoint_answer_keeps_the_decision_time():
    label = make_label(call_with(REAL), 1, "cut_off", "incomplete")
    assert label["answer"] == "incomplete" and label["decision_at"] == 21.064 and label["span"]
    assert "transcript" not in label


def test_answers_are_checked_against_the_flag():
    call = call_with(REAL)
    with pytest.raises(LabelError, match="no late_end flag"):
        make_label(call, 1, "late_end", "complete")
    with pytest.raises(LabelError, match="takes one of"):
        make_label(call, 1, "cut_off", "corrected")
    with pytest.raises(LabelError, match="no cut_off flag"):
        make_label(call, 0, "cut_off", "complete")
    with pytest.raises(LabelError, match="aren't reviewed"):
        make_label(call, 1, "slow_reply", "confirmed")


def test_a_correction_needs_the_text_and_keeps_what_was_heard():
    log = {
        "turns": [
            {"index": 0, "speech": [[1.0, 3.0]], "end": 3.3, "ended_by": "model", "predictions": [], "text": "mera pin code 4 0 0 0 1 7 hai"},
            {"index": 1, "speech": [[6.0, 7.5]], "end": 7.8, "ended_by": "model", "predictions": [], "text": "nahi, maine kaha 400070"},
        ],
        "agent_speech": [],
    }
    call = call_with(log)
    assert [(f["turn"], f["type"]) for f in call["flags"]] == [(0, "caller_correction")]
    with pytest.raises(LabelError, match="Type what the caller said"):
        make_label(call, 0, "caller_correction", "corrected", "  ")
    label = make_label(call, 0, "caller_correction", "corrected", " mera pin code 400070 hai ")
    assert label["transcript"] == "mera pin code 400070 hai" and label["heard"] == "mera pin code 4 0 0 0 1 7 hai"
    assert "decision_at" not in label
    assert make_label(call, 0, "caller_correction", "dismissed").get("transcript") is None


def test_one_label_per_flag_and_undo():
    a = {"turn": 1, "flag": "cut_off", "answer": "incomplete"}
    b = {"turn": 1, "flag": "cut_off", "answer": "complete"}
    c = {"turn": 0, "flag": "missed_speech", "answer": "dismissed"}
    labels = upsert(upsert(upsert([], a), c), b)
    assert labels == [c, b]
    assert remove(labels, 1, "cut_off") == [c]
    assert tally([{"labels": labels}, {"labels": [a]}, {}]) == {"complete": 1, "dismissed": 1, "incomplete": 1}


def test_answered_flags_leave_the_queue():
    call = call_with(REAL)
    call["labels"] = [make_label(call, 1, "cut_off", "unsure")]
    assert pending(call) == []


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
async def test_review_queue_and_labels_endpoints(client):
    from app.core.store import CallRepo

    agent_id = f"agent-{uuid.uuid4().hex[:6]}"
    recorded, unrecorded = f"call-{uuid.uuid4().hex[:8]}", f"call-{uuid.uuid4().hex[:8]}"
    flags = flag_call(REAL)
    await CallRepo.create(recorded, agent_id=agent_id, agent_version=4, turn_log=REAL, flags=flags, recording={"file": "x.flac"})
    # No audio, nothing to listen to: not queued.
    await CallRepo.create(unrecorded, agent_id=agent_id, agent_version=4, turn_log=REAL, flags=flags)

    queue = (await client.get("/api/review", params={"agent_id": agent_id})).json()
    assert queue["pending"] == 1 and queue["answers"] == {}
    (item,) = queue["items"]
    assert item["call_id"] == recorded and item["flag"]["type"] == "cut_off" and item["agent_version"] == 4

    bad = await client.put(f"/api/calls/{recorded}/labels", json={"turn": 1, "flag": "cut_off", "answer": "corrected"})
    assert bad.status_code == 422 and "takes one of" in bad.json()["detail"]
    missing = await client.put("/api/calls/nope/labels", json={"turn": 1, "flag": "cut_off", "answer": "complete"})
    assert missing.status_code == 404

    r = await client.put(f"/api/calls/{recorded}/labels", json={"turn": 1, "flag": "cut_off", "answer": "incomplete"})
    assert r.status_code == 200 and r.json()["label"]["decision_at"] == 21.064
    queue = (await client.get("/api/review", params={"agent_id": agent_id})).json()
    assert queue["pending"] == 0 and queue["answers"] == {"incomplete": 1}
    detail = (await client.get(f"/api/calls/{recorded}")).json()
    assert detail["labels"][0]["answer"] == "incomplete"

    r = await client.delete(f"/api/calls/{recorded}/labels", params={"turn": 1, "flag": "cut_off"})
    assert r.status_code == 200 and r.json()["labels"] == []
    assert (await client.get("/api/review", params={"agent_id": agent_id})).json()["pending"] == 1
