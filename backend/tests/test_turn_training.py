"""Retraining Smart Turn, its benchmark, and the rule that only a better model goes live."""
import json
import uuid

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient

from app.agents import turn_models
from app.agents.schema import TurnTakingConfig
from app.quality import turn_training as tt
from app.quality.labels import ENDPOINT_FLAGS
from app.quality.turn_model import TurnModel


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(turn_models, "models_dir", lambda: tmp_path)
    return tmp_path


def put_model(folder, name="better", **changes):
    """A model file with the report of a passed benchmark, unless changed."""
    path = folder / f"{name}.onnx"
    path.write_bytes(open(tt._bundled_path(), "rb").read())
    report = {
        "sha256": turn_models.sha256(path), "compared_with": turn_models.BUNDLED, "calls": "real", "agent_id": "a1",
        "gate": {"passed": True}, **changes,
    }
    (folder / f"{name}.json").write_text(json.dumps(report))
    return path


# ── labels ────────────────────────────────────────────────────────────────────

def call(turns, agent, labels=()):
    return {
        "id": "c1", "labels": list(labels), "recording": {},
        "turn_log": {"clock": "recording", "turns": turns, "agent_speech": agent},
    }


def turn(index, speech, *predictions):
    return {"index": index, "speech": speech, "predictions": [{"at": at, "complete": True, "p": 0.9} for at in predictions]}


def test_a_pause_is_labelled_by_what_the_caller_did_next():
    rows = tt.examples(call(
        [turn(0, [[1.0, 2.0], [2.6, 4.0]], 2.2, 4.2), turn(1, [[9.0, 10.0]], 10.2)],
        agent=[[5.0, 8.0]],
    ))
    # went on after 0.6 s; answered; nobody spoke after the last one, so it says nothing
    assert [(r["turn"], r["complete"]) for r in rows] == [(0, False), (0, True)]
    assert rows[0]["file_window"] == [0.5, 2.2]


def test_a_reviewer_overrules_the_outcome():
    label = {"flag": sorted(ENDPOINT_FLAGS)[0], "turn": 0, "decision_at": 4.2, "answer": "incomplete"}
    rows = tt.examples(call([turn(0, [[1.0, 4.0]], 4.2)], agent=[[5.0, 8.0]], labels=[label]))
    assert [(r["complete"], r["source"]) for r in rows] == [(False, "review")]


def test_calls_off_the_recording_clock_are_skipped():
    log = call([turn(0, [[1.0, 2.0]], 2.2)], agent=[[3.0, 4.0]])
    log["turn_log"]["clock"] = "call"
    assert tt.examples(log) == []


# ── split, model, gate ────────────────────────────────────────────────────────

def test_held_out_callers_depend_only_on_who_they_are():
    callers = [f"caller-{i}" for i in range(40)]
    held = tt.held_out(callers)
    assert held == tt.held_out(callers[::-1] * 3) and len(held) == 10
    assert len(tt.held_out(callers[:7])) == 3 and len(tt.held_out(callers * 2)) == 10
    assert len(tt.held_out([f"c{i}" for i in range(100)])) == 20
    assert len(tt.held_out(callers[:5])) == tt.MIN_TEST_CALLERS


def noise(seed, secs=1.0):
    return np.random.default_rng(seed).normal(0, 0.05, int(16000 * secs)).astype(np.float32)


def test_the_exported_model_says_what_was_trained(tmp_path):
    encode, clips = tt.Encoder(), [noise(i, 0.5 + i / 5) for i in range(12)]
    rows = np.array([encode(c) for c in clips])
    bundled = TurnModel()
    # the encoder keeps the bundled model's own answer
    assert np.allclose(tt.predict(None, rows), [bundled.probability(c) for c in clips], atol=1e-5)

    done = np.arange(12) % 2
    head = tt.train(rows, done, rows[:0], done[:0])
    tt.export(head, tmp_path / "m.onnx")
    model = TurnModel(path=str(tmp_path / "m.onnx"))
    said = [model.probability(c) for c in clips]
    assert model.name == "m" and np.allclose(tt.predict(head, rows), said, atol=1e-4)
    assert np.allclose(tt.predict(tt.load_head(str(tmp_path / "m.onnx")), rows), said, atol=1e-4)
    assert tt.score(np.array(said), done)["balanced_accuracy"] > tt.score(tt.predict(None, rows), done)["balanced_accuracy"]


def test_gain_interval_counts_callers_not_pauses():
    done = np.array([0, 1] * 100)
    old, new = np.full(200, 0.9), np.where(done == 1, 0.9, 0.1)
    low, high = tt.gain_interval(old, new, done, [f"c{i // 2}" for i in range(200)])
    assert low == high == 0.5
    # the whole gain from one caller out of ten is no evidence
    new = np.where((done == 0) & (np.arange(200) < 20), 0.1, 0.9)
    low, _ = tt.gain_interval(old, new, done, [f"c{i // 20}" for i in range(200)])
    assert low == 0


GOOD = {"balanced_accuracy": 0.8, "cut_off_rate": 0.1, "pauses": 500}
OLD = {"balanced_accuracy": 0.7, "cut_off_rate": 0.2, "pauses": 500}
KEPT = {"hin": {"old": {"balanced_accuracy": 0.90}, "new": {"balanced_accuracy": 0.895}}}


def test_gate_passes_a_better_model():
    assert tt.gate(OLD, GOOD, [0.05, 0.15], KEPT, 1000, 10)["passed"] is True


@pytest.mark.parametrize("failing, args", [
    ("better_on_unheard_callers", (OLD, GOOD, [-0.01, 0.15], KEPT, 1000, 10)),
    ("better_on_unheard_callers", (OLD, OLD, [0.0, 0.0], KEPT, 1000, 10)),
    ("no_more_cut_offs", (OLD, {**GOOD, "cut_off_rate": 0.21}, [0.05, 0.15], KEPT, 1000, 10)),
    ("public_clips_kept", (OLD, GOOD, [0.05, 0.15], {"hin": {"old": {"balanced_accuracy": 0.9}, "new": {"balanced_accuracy": 0.88}}}, 1000, 10)),
    ("public_clips_kept", (OLD, GOOD, [0.05, 0.15], {}, 1000, 10)),
    ("enough_data", (OLD, GOOD, [0.05, 0.15], KEPT, 10, 10)),
    ("enough_data", (OLD, GOOD, [0.05, 0.15], KEPT, 1000, 9)),
])
def test_gate_stops_a_model_that_is_not_better(failing, args):
    result = tt.gate(*args)
    assert result["passed"] is False and [k for k, ok in result["checks"].items() if not ok] == [failing]


def test_retrain_scores_only_callers_it_never_heard(folder, monkeypatch):
    rows = [
        {"call_id": f"c{i}", "turn": 0, "complete": bool(i % 2), "source": "outcome", "audio": noise(i)}
        for i in range(24)
    ]
    caller_of = {f"c{i}": f"p{i // 4}" for i in range(24)}
    x = np.array([tt.Encoder()(noise(100 + i)) for i in range(4)])
    public = [x, np.array([0, 1, 0, 1])]
    encoded, encode = [], tt.Encoder.__call__
    monkeypatch.setattr(tt.Encoder, "__call__", lambda self, audio: encoded.append(audio) or encode(self, audio))
    report = tt.retrain(rows, caller_of, public, {"hin": public}, folder / "m.onnx", calls="real", agent_id="a1")
    assert (report["unheard_callers"]["callers"], report["training"]["callers"]) == (3, 3)
    assert len(encoded) == report["training"]["pauses"] == 12  # training never touched the held-out audio
    held = {f"c{i}" for i in range(24) if caller_of[f"c{i}"] in tt.held_out(caller_of.values())}
    assert not any(np.array_equal(a, rows[int(c[1:])]["audio"]) for a in encoded for c in held)
    assert report["unheard_callers"]["new"]["pauses"] == 12 and "per_caller" not in report
    # far too few pauses to prove anything: written, but it can't run
    assert report["gate"]["passed"] is False
    assert json.loads((folder / "m.json").read_text())["sha256"] == turn_models.sha256(folder / "m.onnx")
    assert turn_models.resolve("m") is None


# ── only a better one goes live ───────────────────────────────────────────────

def test_a_model_that_passed_runs_on_calls(folder):
    path = put_model(folder)
    assert turn_models.resolve("better") == str(path) and TurnModel("better").name == "better"


@pytest.mark.parametrize("changes", [
    {"gate": {"passed": False}}, {"gate": {}}, {"sha256": "0" * 64}, {"calls": "simulated"}, {"calls": None},
])
def test_an_unproven_model_never_runs(folder, changes):
    put_model(folder, **changes)
    assert turn_models.resolve("better") is None and TurnModel("better").name == turn_models.BUNDLED
    assert turn_models.available()[1]["live_ok"] is False


def test_a_swapped_or_unreported_or_missing_file_never_runs(folder):
    path = put_model(folder)
    assert turn_models.resolve("better")
    path.write_bytes(path.read_bytes() + b"x")
    assert turn_models.resolve("better") is None
    put_model(folder)
    (folder / "better.json").unlink()
    assert turn_models.resolve("better") is None
    assert turn_models.resolve("gone") is None and turn_models.resolve("../better") is None and turn_models.resolve("") is None


def test_the_call_pipeline_loads_the_resolved_model(folder, monkeypatch):
    from app.agents import smart_turn, turns

    seen = []
    real = smart_turn.TimedSmartTurn.__init__

    def spy(self, *args, **kwargs):
        seen.append(kwargs.get("smart_turn_model_path"))
        real(self, *args, **kwargs)

    monkeypatch.setattr(smart_turn.TimedSmartTurn, "__init__", spy)
    path = put_model(folder)
    put_model(folder, "worse", gate={"passed": False})
    for name in ("better", "worse", ""):
        turns.build_turn_params(TurnTakingConfig(smart_turn_model=name))
    assert seen == [str(path), None, None]


def test_switching_needs_a_win_over_the_running_model_on_the_agents_calls(folder):
    put_model(folder)
    put_model(folder, "next", compared_with="better")
    assert turn_models.switch_refusal("better", "", "a1") is None
    assert "another agent" in turn_models.switch_refusal("better", "", "a2")
    assert "compared with better" in turn_models.switch_refusal("next", "", "a1")
    assert turn_models.switch_refusal("next", "better", "a1") is None
    put_model(folder, "sideways")  # beat the bundled model, never met "better"
    assert "not with better" in turn_models.switch_refusal("sideways", "better", "a1")
    assert turn_models.switch_refusal("", "better", "a1") is None and turn_models.switch_refusal("gone", "gone", "a1") is None


@pytest.mark.db
async def test_studio_cannot_save_an_unproven_model(folder, monkeypatch):
    from app.agents.repo import AgentRepo
    from app.api.main import app
    from app.core.store import init_db

    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    await init_db()
    agent = await AgentRepo.create("Turns", agent_id=f"turns-{uuid.uuid4().hex[:6]}")
    put_model(folder, agent_id=agent.id)
    put_model(folder, "worse", agent_id=agent.id, gate={"passed": False})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async def save(name):
            config = (await AgentRepo.get(agent.id)).config.model_dump(mode="json")
            config["turn_taking"]["smart_turn_model"] = name
            return await client.put(f"/api/agents/{agent.id}", json={"config": config})

        refused = await save("worse")
        assert refused.status_code == 422 and "did not beat" in refused.json()["detail"]
        assert (await AgentRepo.get(agent.id)).version == 1
        assert (await save("better")).status_code == 200
        assert (await AgentRepo.get(agent.id)).config.turn_taking.smart_turn_model == "better"
        listed = {m["name"]: m["live_ok"] for m in (await client.get("/api/turn-models")).json()["models"]}
        assert listed == {"": True, "better": True, "worse": False}


@pytest.mark.db
@pytest.mark.parametrize("passed", [True, False])
async def test_the_script_puts_only_a_passed_model_live(folder, monkeypatch, passed):
    from app.agents.repo import AgentRepo
    from app.core.store import CallRepo, init_db
    from scripts import retrain_turn_model as script

    await init_db()
    agent = await AgentRepo.create("Retrain", agent_id=f"retrain-{uuid.uuid4().hex[:6]}")
    for i, channel in enumerate(["phone"] * 4 + ["test"]):
        await CallRepo.create(
            f"call-{uuid.uuid4().hex[:8]}", agent_id=agent.id, agent_version=1, channel=channel, caller_number=f"+9100000000{i}",
            recording={"file": "x.flac"}, turn_log=call([turn(0, [[1.0, 2.0]], 2.2)], [[3.0, 4.0]])["turn_log"],
        )
    used = {}

    def retrain(rows, caller_of, train, test, out, current, **kwargs):
        used.update(kwargs, callers={caller_of[r["call_id"]] for r in rows})
        put_model(folder, out.stem, agent_id=kwargs["agent_id"], calls=kwargs["calls"], gate={"passed": passed})
        return json.loads(out.with_suffix(".json").read_text())

    async def no_close():
        pass

    monkeypatch.setattr(script, "close_db", no_close)  # the test session shares the client
    monkeypatch.setattr(script, "models_dir", lambda: folder)
    monkeypatch.setattr(script, "public_clips", lambda *_: [np.zeros((2, 385)), np.array([0, 1])])
    monkeypatch.setattr(script, "show", lambda _: None)
    monkeypatch.setattr(script.turn_training, "load_audio", lambda rows, _: list(rows))
    monkeypatch.setattr(script.turn_training, "Encoder", lambda: None)
    monkeypatch.setattr(script.turn_training, "retrain", retrain)
    monkeypatch.setattr("sys.argv", ["retrain", "--agent", agent.id, "--name", "candidate", "--apply"])
    if passed:
        await script.main()
    else:
        with pytest.raises(SystemExit, match="did not beat"):
            await script.main()
    saved = await AgentRepo.get(agent.id)
    assert (saved.version, saved.config.turn_taking.smart_turn_model) == ((2, "candidate") if passed else (1, ""))
    # real calls only, told apart by number
    assert used["calls"] == "real" and used["callers"] == {f"+9100000000{i}" for i in range(4)}
