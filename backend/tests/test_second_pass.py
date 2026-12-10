import base64
import io
import json
import uuid
from pathlib import Path

import httpx
import numpy as np
import pytest
import soundfile as sf
from httpx import ASGITransport, AsyncClient

from app.quality import second_pass
from app.quality.labels import make_label
from app.quality.second_pass import all_flags, differs, mismatch_flags, skeleton, skeletons, transcribe

REAL = {**json.loads((Path(__file__).parent / "fixtures" / "turn_log_address_cutoff.json").read_text()), "clock": "recording"}
RATE = 16000


@pytest.mark.parametrize(
    "devanagari, latin",
    [("मेरा", "mera"), ("ऑर्डर", "order"), ("कन्फर्म", "confirm"), ("अच्छा", "accha"), ("एड्रेस", "address"), ("हाँ", "haan"), ("डिलीवरी", "delivery"), ("चाय", "chai")],
)
def test_words_match_across_scripts(devanagari, latin):
    assert skeleton(devanagari) == skeleton(latin)


def test_skeletons_keep_numbers_and_drop_empty_words():
    assert skeletons("Pin code ४०० ०७० hai, aa") == ["pn", "kd", "400070"]


def test_same_words_in_another_script_are_not_a_mismatch():
    assert differs("मेरा ऑर्डर कब आएगा", "mera order kab aayega") is None
    assert differs("haan ji", "") is None  # Gemini heard nothing: not its call
    # Deepgram writes numbers as Hindi words, Gemini as digits.
    assert differs("मकान नंबर बारह, MG road", "makaan number 12, MG road") is None


def test_other_numbers_or_other_words_are():
    assert differs("pin code 400017", "pin code 400070") == "Gemini heard 400070 where the live transcript has 400017"
    assert differs("pin code", "pin code 400070") == "Gemini heard 400070 where the live transcript has none"
    why = differs("bandar mein chhod do", "Bandra West mein delivery karna")
    assert why and why.startswith("Gemini heard something else")
    assert differs("haan", "nahi ji") is None  # too short to call


def with_check(texts):
    return {"model": "gemini-2.5-flash", "turns": {str(k): v for k, v in texts.items()}}


def test_flags_from_the_second_listen():
    check = with_check({0: "Hi, what can you help me with?", 1: "Can you tell me about order 4521?", 2: "Great, tomorrow morning works for me."})
    (flag,) = mismatch_flags(REAL, check)
    assert flag["type"] == "asr_mismatch" and flag["stage"] == "asr" and flag["turn"] == 1
    assert flag["heard"] == REAL["turns"][1]["text"] and flag["second"] == "Can you tell me about order 4521?"
    flags = all_flags(REAL, check)
    assert any(f["type"] == "cut_off" for f in flags) and flag in flags
    assert all_flags(REAL, None) == sorted(all_flags(REAL, {}), key=lambda f: (f["turn"], f["type"]))


def test_transcript_flags_carry_geminis_version():
    log = {"turns": [{"index": 0, "speech": [[1.0, 3.0]], "text": "", "end": 3.5, "ended_by": "model"}]}
    (flag,) = all_flags(log, with_check({0: "haan ji bilkul"}))
    assert flag["type"] == "missed_speech" and flag["second"] == "haan ji bilkul"


def test_an_asr_mismatch_is_reviewed_like_a_transcript():
    call = {"id": "c", "turn_log": REAL, "flags": mismatch_flags(REAL, with_check({1: "Can you tell me about order 4521?"}))}
    label = make_label(call, 1, "asr_mismatch", "corrected", "Can you tell me about order 4521?")
    assert label["heard"] == REAL["turns"][1]["text"] and label["transcript"] == "Can you tell me about order 4521?"


# ── Gemini ────────────────────────────────────────────────────────────────────

async def test_one_request_for_all_clips():
    seen = {}

    def reply(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["key"], seen["body"] = request.url.path, request.url.params["key"], json.loads(request.content)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(["haan ji", " 400070 "])}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        texts = await transcribe([b"one", b"two"], key="k", model="gemini-2.5-flash", keyterms=["Zivo"], client=client)
    assert texts == ["haan ji", "400070"]
    assert seen["url"].endswith("/models/gemini-2.5-flash:generateContent") and seen["key"] == "k"
    parts = seen["body"]["contents"][0]["parts"]
    assert "Zivo" in parts[0]["text"] and [p["text"] for p in parts[1::2]] == ["Clip 1:", "Clip 2:"]
    assert parts[2]["inline_data"] == {"mime_type": "audio/flac", "data": base64.b64encode(b"one").decode()}
    assert seen["body"]["generationConfig"]["responseSchema"]["type"] == "ARRAY"


async def test_retries_while_gemini_is_overloaded(monkeypatch):
    monkeypatch.setattr(second_pass, "RETRY_DELAYS", (0.0, 0.0))
    calls = []

    def reply(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={"error": {"message": "high demand"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '["ok"]'}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        assert await transcribe([b"a"], key="k", model="m", client=client) == ["ok"]
    assert len(calls) == 3

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404, text="gone"))) as client:
        with pytest.raises(RuntimeError, match="answered 404: gone"):
            await transcribe([b"a"], key="k", model="m", client=client)


async def test_a_wrong_count_of_transcripts_is_an_error():
    def reply(request):
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '["only one"]'}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(ValueError, match="1 transcripts for 2 clips"):
            await transcribe([b"a", b"b"], key="k", model="m", client=client)


@pytest.fixture
def rec_dir(tmp_path, monkeypatch):
    from app.config import get_app_config

    cfg = get_app_config()
    monkeypatch.setattr("app.recording.store.get_app_config", lambda: cfg.model_copy(update={"recording": {"dir": str(tmp_path), "retention_days": 30}}))
    return tmp_path


def write_recording(folder, call_id, secs=30.0):
    sf.write(folder / f"{call_id}.flac", np.zeros((int(secs * RATE), 2), dtype=np.float32), RATE, subtype="PCM_16")


async def test_each_turn_is_cut_from_the_recording(rec_dir, monkeypatch):
    write_recording(rec_dir, "c9")
    clips = []

    async def fake(batch, **kwargs):
        clips.extend(batch)
        return [f"turn {i}" for i in range(len(batch))]

    monkeypatch.setattr(second_pass, "transcribe", fake)
    check = await second_pass.check_call("c9", REAL, {"sync": [[0.0, 0.1]]})
    assert check["turns"] == {"0": "turn 0", "1": "turn 1", "2": "turn 2"} and check["model"]
    audio, rate = sf.read(io.BytesIO(clips[2]))
    turn = REAL["turns"][2]
    assert rate == RATE and len(audio) / rate == pytest.approx(turn["speech"][-1][1] - turn["speech"][0][0] + 0.6, abs=0.01)
    assert await second_pass.check_call("missing", REAL, None) is None


def test_runs_only_with_a_key(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert not second_pass.enabled()
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    assert second_pass.enabled()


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
async def test_reflagging_keeps_the_second_listen_and_it_is_scored(client):
    from app.agents.repo import AgentRepo
    from app.core.store import CallRepo

    agent = await AgentRepo.create("Second", agent_id=f"sp-{uuid.uuid4().hex[:6]}")
    call_id = f"call-{uuid.uuid4().hex[:8]}"
    check = with_check({1: "Can you tell me about order 4521?"})
    await CallRepo.create(call_id, agent_id=agent.id, turn_log=REAL, asr_check=check)
    flags = (await client.post(f"/api/calls/{call_id}/flags")).json()["flags"]
    assert [f["turn"] for f in flags if f["type"] == "asr_mismatch"] == [1]

    put = await client.put(f"/api/calls/{call_id}/labels", json={"turn": 1, "flag": "asr_mismatch", "answer": "corrected", "transcript": "Can you tell me about order 4521?"})
    assert put.status_code == 200, put.text
    body = (await client.get(f"/api/agents/{agent.id}/asr")).json()
    assert body["second_pass"]["cases"] == 1 and body["second_pass"]["wer"] == 0.0 and body["second_pass"]["entity_accuracy"] == 1.0
    assert body["live"]["entity_accuracy"] == 0.0
