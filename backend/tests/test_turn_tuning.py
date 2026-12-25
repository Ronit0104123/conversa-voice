import asyncio
import json
import random
import uuid
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from httpx import ASGITransport, AsyncClient
from pipecat.audio.vad.vad_analyzer import VADAnalyzer, VADParams, VADState

from app.agents.schema import TurnTakingConfig
from app.quality import turn_tuning
from app.quality.flags import flag_call
from app.quality.labels import make_label
from app.quality.turn_replay import FRAME_SECS, caller_turns, live_outcomes, score, simulate, summarize, vad_scores, vad_spans
from app.quality.turn_tuning import CallReplay, grid, suggest, tune

REAL = {**json.loads((Path(__file__).parent / "fixtures" / "turn_log_address_cutoff.json").read_text()), "clock": "recording"}
RATE = 16000


# ── VAD ───────────────────────────────────────────────────────────────────────

class ScriptedVAD(VADAnalyzer):
    """Pipecat's VAD state machine, fed scores instead of a model."""

    def __init__(self, confidence, volume, params):
        super().__init__(params=params)
        self.set_sample_rate(RATE)
        self._scores = iter(zip(confidence, volume))
        self._volume = 0.0

    def num_frames_required(self):
        return 512

    def voice_confidence(self, buffer):
        conf, self._volume = next(self._scores)
        return conf

    def _get_smoothed_volume(self, audio):
        return self._volume


def pipecat_spans(confidence, volume, params):
    vad, spans, state, began = ScriptedVAD(confidence, volume, params), [], VADState.QUIET, 0.0
    for i in range(len(confidence)):
        new = vad._run_analyzer(bytes(1024))
        now = round((i + 1) * FRAME_SECS, 3)
        if new == VADState.SPEAKING and state in (VADState.QUIET, VADState.STARTING):
            began = now
        if new == VADState.QUIET and state in (VADState.SPEAKING, VADState.STOPPING):
            spans.append((began, now))
        state = new
    return spans


@pytest.mark.parametrize("stop_secs", [0.2, 0.3, 0.5, 0.8])
def test_vad_spans_match_pipecats_state_machine(stop_secs):
    rng = random.Random(stop_secs)
    confidence, volume = [], []
    for _ in range(120):  # runs of speech and silence of random lengths, some noisy
        speech = rng.random() < 0.5
        for _ in range(rng.randint(1, 25)):
            confidence.append(rng.uniform(0.75, 1.0) if speech else rng.uniform(0.0, 0.69))
            volume.append(rng.uniform(0.5, 1.0))
    params = VADParams(confidence=0.7, start_secs=0.2, stop_secs=stop_secs)
    ours = vad_spans(confidence, volume, threshold=0.7, start_secs=0.2, stop_secs=stop_secs)
    assert ours == pipecat_spans(confidence, volume, params) and len(ours) >= 4


def test_silero_scores_every_frame():
    confidence, volume = vad_scores(np.zeros(RATE, dtype=np.int16), RATE)
    assert len(confidence) == len(volume) == RATE // 512
    assert float(confidence.max()) < 0.5 and float(volume.max()) == 0.0


# ── Smart Turn and the wait cap ───────────────────────────────────────────────

def judge_by_end(done_after):
    calls = []

    def predict(start, end):
        calls.append((round(start, 3), round(end, 3)))
        return 0.9 if end in done_after else 0.2

    return predict, calls


def test_a_not_done_verdict_waits_for_the_caller_to_go_on():
    spans = [(1.0, 2.0), (2.3, 3.0), (6.0, 7.0)]
    predict, calls = judge_by_end({3.0, 7.0})
    ends = simulate(spans, predict, start_secs=0.2, max_wait_secs=1.0, audio_end=10.0)
    assert ends == [{"at": 3.0, "by": "model", "p": 0.9}, {"at": 7.0, "by": "model", "p": 0.9}]
    # Smart Turn keeps 0.5 s + VAD's start_secs before the speech began, for
    # the whole turn.
    assert calls == [(0.3, 2.0), (0.3, 3.0), (5.3, 7.0)]


def test_the_wait_cap_ends_the_turn_and_a_new_one_begins():
    predict, calls = judge_by_end({7.0})
    ends = simulate([(1.0, 2.0), (2.3, 3.0), (6.0, 7.0)], predict, start_secs=0.2, max_wait_secs=0.2, audio_end=10.0)
    assert [(e["at"], e["by"]) for e in ends] == [(2.2, "wait_cap"), (3.2, "wait_cap"), (7.0, "model")]
    assert calls[1] == (1.6, 3.0)  # the buffer started over at 2.3


def test_smart_turn_hears_at_most_8_seconds_and_the_call_can_end_first():
    predict, calls = judge_by_end(set())
    assert simulate([(1.0, 12.0)], predict, start_secs=0.2, max_wait_secs=1.0, audio_end=12.5) == []
    assert calls == [(4.0, 12.0)]


# ── What the caller really did ────────────────────────────────────────────────

def real_call(labels=(), **extra):
    call = {"id": "c1", "turn_log": REAL, "flags": flag_call(REAL), **extra}
    call["labels"] = [make_label(call, *args) for args in labels]
    return call


def test_a_cut_off_turn_joins_the_one_the_caller_went_on_in():
    turns = caller_turns(real_call(), audio_end=30.0)
    assert [(t["start"], t["end"], t["turns"], t["skip"]) for t in turns] == [
        (6.108, 7.547, [0], False),
        (18.948, 24.785, [1, 2], False),
    ]
    assert turns[0]["next"] == 18.948 and turns[1]["next"] == 30.0
    live = live_outcomes(real_call(), turns)
    # The wait runs to Smart Turn's verdict, not to the end (which waited for
    # the transcript too).
    decided = REAL["turns"][0]["predictions"][-1]
    assert [o["cut_off"] for o in live] == [False, True] and [o["by"] for o in live] == ["model", "model"]
    assert live[0]["wait"] == pytest.approx(decided.get("heard_until", decided["at"]) - 7.547)


def test_a_reviewer_overrules_the_flag_and_unsure_turns_are_left_out():
    complete = caller_turns(real_call(labels=[(1, "cut_off", "complete")]), audio_end=30.0)
    assert [t["turns"] for t in complete] == [[0], [1], [2]]
    unsure = caller_turns(real_call(labels=[(1, "cut_off", "unsure")]), audio_end=30.0)
    assert [(t["turns"], t["skip"]) for t in unsure] == [([0], False), ([1], True), ([2], False)]


def test_times_are_moved_onto_the_recording():
    turns = caller_turns(real_call(recording={"sync": [[0.0, 0.1]]}), audio_end=30.0)
    assert turns[0]["start"] == 6.208 and turns[1]["end"] == 24.885


def test_scoring_cut_offs_and_waits():
    turns = [{"start": 1.0, "end": 3.0, "next": 6.0, "skip": False}, {"start": 6.0, "end": 7.0, "next": 9.0, "skip": True}]
    ends = [{"at": 2.2, "by": "wait_cap"}, {"at": 3.4, "by": "model"}]
    assert score(turns, ends) == [{"cut_off": True, "wait": pytest.approx(0.4), "by": "model"}]
    # Never ended before the caller spoke again: waited at least until then.
    assert score(turns, [])[0] == {"cut_off": False, "wait": 3.0, "by": "caller_spoke"}


def test_summary_ranks_by_waits_plus_cut_offs():
    outcomes = [{"cut_off": True, "wait": 0.2, "by": "model"}, {"cut_off": False, "wait": 0.6, "by": "wait_cap"}]
    s = summarize(outcomes, cut_off_cost_secs=2.0)
    assert s["cut_off_rate"] == 0.5 and s["wait_p50_ms"] == 400 and s["ended_by_model"] == 0.5
    assert s["cost"] == pytest.approx(0.4 + 1.0)
    assert summarize([], 2.0)["cost"] is None


# ── Tuning ────────────────────────────────────────────────────────────────────

def synthetic_call(blocks=6):
    """Every 10 s the caller says something, pauses 0.6 s, and finishes; a
    Smart Turn that is always right."""
    speech, turns, true_ends = [], [], []
    for b in range(blocks):
        t = b * 10.0
        runs = [[t + 1.0, t + 2.0], [t + 2.6, t + 3.5]]
        speech += runs
        true_ends.append(t + 3.5)
        turns.append({"index": b, "speech": runs, "end": t + 3.8, "ended_by": "model", "reply": [t + 4.5, t + 6.0]})
    secs = blocks * 10.0
    frames = int(secs / FRAME_SECS)
    times = (np.arange(frames) + 0.5) * FRAME_SECS
    confidence = np.array([0.95 if any(a <= x < b for a, b in speech) else 0.05 for x in times], dtype=np.float32)
    volume = np.ones(frames, dtype=np.float32)
    # 10 ms ticks in the audio, so the judge can tell where a window ends.
    audio = (np.arange(int(secs * RATE)) // 160).astype(np.int16)

    def judge(window):
        end = float(window[-1]) * 32768.0 / 100.0
        return 0.9 if any(0.0 < end - e < 1.0 for e in true_ends) else 0.2

    call = {"id": f"syn-{uuid.uuid4().hex[:6]}", "turn_log": {"turns": turns, "clock": "recording"}, "flags": [], "labels": []}
    turn_tuning._SCORES[call["id"]] = (confidence, volume)
    return CallReplay(call, audio, RATE, judge, "test")


def test_tuning_finds_the_wait_that_stops_the_cut_offs(monkeypatch):
    monkeypatch.setattr(turn_tuning, "MIN_TURNS", 5)
    cfg = TurnTakingConfig(vad_stop_secs=0.2, smart_turn_max_wait_secs=0.5)
    seen = []
    result = tune([synthetic_call()], cfg, progress=lambda done, total: seen.append(done), total=1)
    rows = {(r["vad_stop_secs"], r["smart_turn_max_wait_secs"]): r for r in result["rows"]}
    assert len(rows) == len(grid(cfg)) and seen == [1] and result["calls"] == 1 and result["turns"] == 6
    # 0.5 s runs out inside the caller's 0.6 s pause; 0.75 s doesn't.
    assert rows[(0.2, 0.5)]["cut_off_rate"] == 1.0 and rows[(0.2, 0.5)]["current"]
    assert rows[(0.2, 0.75)]["cut_off_rate"] == 0.0 and abs(rows[(0.2, 0.75)]["wait_p50_ms"] - 192) <= 32  # VAD stop, within a frame
    assert result["suggestion"]["vad_stop_secs"] == 0.2 and result["suggestion"]["smart_turn_max_wait_secs"] == 0.75
    assert result["live"]["cut_off_rate"] == 0.0


def test_no_suggestion_without_enough_turns_or_gain():
    cfg = TurnTakingConfig(vad_stop_secs=0.2, smart_turn_max_wait_secs=0.5)
    result = tune([synthetic_call(blocks=2)], cfg)
    assert result["suggestion"] is None and "at least" in result["reason"]
    rows = [{"current": False, "cost": 1.0, "turns": 50}, {"current": True, "cost": 1.02, "turns": 50}]
    assert suggest(rows)[0] is None


def test_verdicts_are_cached_per_call():
    replay = synthetic_call(blocks=2)
    calls = []
    replay._judge = lambda w: calls.append(1) or 0.2
    replay.predict(1.0, 2.0)
    replay.predict(1.0, 2.0)
    assert len(calls) == 1


# ── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def rec_dir(tmp_path, monkeypatch):
    from app.config import get_app_config

    cfg = get_app_config()
    monkeypatch.setattr("app.recording.store.get_app_config", lambda: cfg.model_copy(update={"recording": {"dir": str(tmp_path), "retention_days": 30}}))
    return tmp_path


@pytest.fixture
async def client(monkeypatch):
    from app.api.main import app
    from app.core.store import init_db

    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def wait_done(client, agent_id):
    for _ in range(300):
        body = (await client.get(f"/api/agents/{agent_id}/turn-tuning")).json()
        if body["status"] != "running":
            return body
        await asyncio.sleep(0.1)
    raise AssertionError("tuning never finished")


@pytest.mark.db
async def test_tuning_endpoints(client, rec_dir):
    from app.agents.repo import AgentRepo
    from app.agents.schema import AgentConfig
    from app.core.store import CallRepo, TurnTuningRepo

    agent = await AgentRepo.create("Tune me", agent_id=f"tune-{uuid.uuid4().hex[:6]}")
    base = f"/api/agents/{agent.id}/turn-tuning"
    assert (await client.get(base)).json() == {"status": "idle"}
    assert (await client.post(base)).status_code == 409  # nothing recorded yet

    call_id = f"call-{uuid.uuid4().hex[:8]}"
    await CallRepo.create(call_id, agent_id=agent.id, agent_version=1, turn_log=REAL, flags=flag_call(REAL), recording={"file": f"{call_id}.flac"})
    sf.write(rec_dir / f"{call_id}.flac", np.zeros((30 * RATE, 2), dtype=np.float32), RATE, subtype="PCM_16")

    started = await client.post(base)
    assert started.status_code == 202 and started.json()["progress"]["total"] == 1
    body = await wait_done(client, agent.id)
    assert body["status"] == "done", body
    result = body["result"]
    assert result["calls"] == 1 and result["agent_version"] == 1 and result["model"] == "smart-turn-v3.2"
    assert any(r["current"] for r in result["rows"]) and result["suggestion"] is None

    # Only what the replay suggested can be applied, and only to the version it replayed.
    better = {"vad_stop_secs": 0.3, "smart_turn_max_wait_secs": 1.5}
    assert (await client.post(f"{base}/apply", json=better)).status_code == 409
    await TurnTuningRepo.save(agent.id, status="done", result={**result, "suggestion": {**better, "cost": 0.5}})
    assert (await client.post(f"{base}/apply", json={**better, "vad_stop_secs": 0.4})).status_code == 409
    applied = await client.post(f"{base}/apply", json=better)
    assert applied.status_code == 200 and applied.json()["version"] == 2
    assert (await AgentRepo.get(agent.id)).config.turn_taking.smart_turn_max_wait_secs == 1.5
    assert (await client.post(f"{base}/apply", json=better)).status_code == 409  # v2 was never replayed

    config = AgentConfig.model_validate({"turn_taking": {"end_of_turn": "silence"}})
    quiet = await AgentRepo.create("Silence", agent_id=f"tune-{uuid.uuid4().hex[:6]}", config=config)
    assert (await client.post(f"/api/agents/{quiet.id}/turn-tuning")).status_code == 409
