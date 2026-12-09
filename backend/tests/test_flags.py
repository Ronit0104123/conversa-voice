import json
import uuid
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.quality.flags import flag_call, summarize
from app.quality.report import aggregate, quality_report

# A real call: Gemini TTS speaking Hinglish into the agent over WebRTC (mock
# STT/LLM/TTS, real VAD and Smart Turn). The caller paused 1.2 s inside
# "Mera address hai, matlab, … baarah, MG Road" and Smart Turn ended the turn.
REAL = json.loads((Path(__file__).parent / "fixtures" / "turn_log_address_cutoff.json").read_text())


def turn(index, speech, end, ended_by="model", predictions=None, **extra):
    return {"index": index, "speech": speech, "end": end, "ended_by": ended_by, "predictions": predictions or [], "barge_in": False, "text": "ok", **extra}


def test_the_real_mid_sentence_pause_is_flagged_as_a_cut_off():
    flags = flag_call(REAL)
    # Also 2.0 s before the reply (mock STT); the agent then talking over the
    # rest of the sentence is the cut-off's doing and isn't counted again.
    assert [(f["turn"], f["type"]) for f in flags] == [(1, "cut_off"), (1, "slow_reply")]
    cut = [f for f in flags if f["type"] == "cut_off"]
    assert len(cut) == 1
    f = cut[0]
    assert f["turn"] == 1 and f["stage"] == "turn_taking" and f["ended_by"] == "model"
    assert f["model_label"] == "incomplete" and f["decision_at"] == 21.064  # Smart Turn's p 0.54 "done"
    assert f["span"][0] == 18.95 and f["span"][1] >= 24.7  # both halves of the sentence
    assert "p 0.54" in f["detail"]


def test_a_clean_turn_raises_nothing():
    log = {"turns": [turn(0, [[1.0, 2.0]], 2.3, predictions=[{"at": 2.2, "complete": True, "p": 0.9}], reply=[2.9, 4.0], text="haan ji")], "agent_speech": [[2.9, 4.0]]}
    assert flag_call(log) == []


def test_a_reply_after_the_agent_spoke_for_a_while_is_not_a_cut_off():
    log = {
        "turns": [
            turn(0, [[1.0, 2.0]], 2.3, predictions=[{"at": 2.2, "complete": True, "p": 0.9}], reply=[2.6, 3.4]),
            turn(1, [[3.7, 4.5]], 4.8),  # 1.4 s after the end, but 1.1 s into the agent's reply
        ],
        "agent_speech": [[2.6, 3.4]],
    }
    assert [f["type"] for f in flag_call(log)] == []


def test_wait_cap_endings():
    late = {"turns": [turn(0, [[1.0, 2.0]], 3.2, "wait_cap", [{"at": 2.25, "complete": False, "p": 0.31}], reply=[3.6, 5.0])], "agent_speech": []}
    (f,) = flag_call(late)
    assert f["type"] == "late_end" and f["model_label"] == "complete" and f["decision_at"] == 2.25

    capped = {
        "turns": [
            turn(0, [[1.0, 2.0]], 3.2, "wait_cap", [{"at": 2.25, "complete": False, "p": 0.2}]),
            turn(1, [[3.5, 4.5]], 4.8),
        ],
        "agent_speech": [],
    }
    (f,) = flag_call(capped)
    assert f["type"] == "cut_off" and f["model_label"] is None  # the model was right; the cap was too short


def test_latency_and_overlap_flags():
    log = {
        "turns": [
            turn(0, [[1.0, 3.0]], 3.3, predictions=[{"at": 3.2, "complete": True, "p": 0.9}], reply=[5.6, 7.0],
                 tools=[{"name": "update_order", "start": 3.4, "end": 6.2}]),
            turn(1, [[8.0, 10.0]], 10.3, predictions=[{"at": 10.2, "complete": True, "p": 0.9}]),
        ],
        "agent_speech": [[5.6, 7.0], [8.2, 9.8]],  # second run talks over turn 1
    }
    kinds = {(f["turn"], f["type"]) for f in flag_call(log)}
    assert kinds == {(0, "slow_reply"), (0, "slow_tool"), (1, "talked_over")}


def test_asr_flags():
    log = {
        "turns": [
            turn(0, [[1.0, 2.0]], 2.3, text="mera pincode 411001 hai", reply=[2.8, 4.0]),
            turn(1, [[5.0, 6.0]], 6.3, text="नहीं, मैंने कहा 411011", reply=[6.8, 8.0], reply_text="Maaf kijiye, kya aap dobara bata sakte hain?"),
            turn(2, [[9.0, 10.5]], 10.8, text=""),
        ],
        "agent_speech": [],
    }
    flags = {(f["turn"], f["type"]): f for f in flag_call(log)}
    assert flags[(0, "caller_correction")]["heard"] == "mera pincode 411001 hai"  # the misheard turn is the earlier one
    assert flags[(1, "agent_asked_again")]["stage"] == "asr"
    assert (2, "missed_speech") in flags
    # "nahi" alone is an answer, not a correction.
    plain = {"turns": [turn(0, [[1.0, 2.0]], 2.3, text="haan"), turn(1, [[5.0, 6.0]], 6.3, text="nahi, cancel kar do")], "agent_speech": []}
    assert flag_call(plain) == []


def test_hangup_turns_are_skipped_and_summaries_add_up():
    log = {**REAL, "turns": REAL["turns"] + [{"index": 3, "speech": [[30.0, 31.0]], "end": None, "ended_by": "hangup", "predictions": [], "text": ""}]}
    flags = flag_call(log)
    summary = summarize(log, flags)
    assert summary["turns"] == 3 and summary["flags"] == {"cut_off": 1, "slow_reply": 1}
    assert summary["p50_end_wait_ms"] is not None and len(summary["reply_ms"]) == 2


def test_quality_report_rates_and_versions():
    calls = [
        {"id": "a", "agent_version": 2, "quality": {"turns": 10, "flags": {"cut_off": 1}, "end_wait_ms": [600, 800], "reply_ms": [900, 1100]}, "flags": [{"type": "cut_off", "turn": 3}]},
        {"id": "b", "agent_version": 1, "quality": {"turns": 10, "flags": {"cut_off": 4, "slow_reply": 2}, "end_wait_ms": [1000], "reply_ms": [2500]}, "flags": []},
        {"id": "c", "agent_version": 1, "quality": {}},  # made before flags existed
    ]
    report = quality_report(calls)
    assert report["overall"]["calls"] == 2 and report["overall"]["turns"] == 20
    assert report["overall"]["rates"] == {"cut_off": 0.25, "slow_reply": 0.1}
    assert report["by_version"]["2"]["rates"] == {"cut_off": 0.1} and report["by_version"]["1"]["rates"]["cut_off"] == 0.4
    assert list(report["by_version"]) == ["2", "1"]
    assert report["recent_flags"] == [{"call_id": "a", "started_at": None, "agent_version": 2, "type": "cut_off", "turn": 3}]
    assert aggregate([])["rates"] == {} and aggregate([])["reply_ms"] == {"p50": None, "p90": None}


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
async def test_reflag_and_agent_quality_endpoints(client):
    from app.core.store import CallRepo

    agent_id, call_id = f"agent-{uuid.uuid4().hex[:6]}", f"call-{uuid.uuid4().hex[:8]}"
    await CallRepo.create(call_id, agent_id=agent_id, agent_version=3, turn_log=REAL)
    r = await client.post(f"/api/calls/{call_id}/flags")
    assert r.status_code == 200 and [f["type"] for f in r.json()["flags"]] == ["cut_off", "slow_reply"]
    detail = (await client.get(f"/api/calls/{call_id}")).json()
    assert detail["flags"][0]["model_label"] == "incomplete" and detail["call"]["flag_count"] == 2
    report = (await client.get(f"/api/agents/{agent_id}/quality")).json()
    assert report["overall"]["turns"] == 3 and report["by_version"]["3"]["flags"] == {"cut_off": 1, "slow_reply": 1}
    assert report["recent_flags"][0]["call_id"] == call_id
    assert (await client.post("/api/calls/missing/flags")).status_code == 404
