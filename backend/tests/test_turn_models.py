import json
import shutil

import numpy as np
import pytest
import soundfile as sf
from pydantic import ValidationError

from app.agents.schema import TurnTakingConfig
from app.agents.turn_models import BUNDLED, available, resolve
from app.quality.turn_bench import TurnModel, benchmark, held_out, load_examples, score, table


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
    from app.config import get_app_config

    cfg = get_app_config()
    monkeypatch.setattr("app.agents.turn_models.get_app_config", lambda: cfg.model_copy(update={"smart_turn": {"models_dir": str(tmp_path)}}))
    return tmp_path


def bundled_onnx():
    from importlib import resources

    return resources.files("pipecat.audio.turn.smart_turn.data").joinpath("smart-turn-v3.2-cpu.onnx")


def test_models_are_the_bundled_one_plus_onnx_files_in_the_folder(models_dir):
    assert [m["name"] for m in available()] == [""]
    shutil.copy(bundled_onnx(), models_dir / "cod-hi-1.onnx")
    (models_dir / "bad name.onnx").write_bytes(b"x")  # not a valid model name
    (models_dir / "notes.txt").write_text("x")
    models = available()
    assert [m["name"] for m in models] == ["", "cod-hi-1"] and models[0]["label"] == f"{BUNDLED} (bundled)"
    assert models[1]["size_mb"] > 1 and not models[1]["bundled"]
    assert resolve("cod-hi-1") == str(models_dir / "cod-hi-1.onnx")


def test_a_missing_model_falls_back_to_the_bundled_one(models_dir):
    assert resolve("") is None and resolve("gone") is None


def test_agents_can_only_name_a_model_not_a_path():
    assert TurnTakingConfig(smart_turn_model="cod-hi-1").smart_turn_model == "cod-hi-1"
    assert TurnTakingConfig().smart_turn_model == ""
    for bad in ("../x", "a/b", "-x", "x" * 65):
        with pytest.raises(ValidationError):
            TurnTakingConfig(smart_turn_model=bad)


def test_the_call_uses_the_agents_model(models_dir, monkeypatch):
    from app.agents.turns import build_turn_params

    shutil.copy(bundled_onnx(), models_dir / "cod-hi-1.onnx")
    seen = {}
    import pipecat.audio.turn.smart_turn.local_smart_turn_v3 as v3

    real_init = v3.LocalSmartTurnAnalyzerV3.__init__

    def spy(self, *, smart_turn_model_path=None, **kw):
        seen["path"] = smart_turn_model_path
        real_init(self, smart_turn_model_path=smart_turn_model_path, **kw)

    monkeypatch.setattr(v3.LocalSmartTurnAnalyzerV3, "__init__", spy)
    build_turn_params(TurnTakingConfig(smart_turn_model="cod-hi-1"))
    assert seen["path"] == str(models_dir / "cod-hi-1.onnx")
    build_turn_params(TurnTakingConfig())
    assert seen["path"] is None


# ── benchmark ─────────────────────────────────────────────────────────────────

def test_scoring_separates_cut_offs_from_late_ends():
    s = score([0.9, 0.8, 0.2, 0.7, 0.1], [True, False, False, True, True])
    assert s["n"] == 5 and s["complete"] == 3 and s["incomplete"] == 2
    assert s["cut_off_rate"] == 0.5  # 1 of 2 not-done turns called done
    assert s["late_rate"] == round(1 / 3, 4)  # 1 of 3 done turns called not done
    assert s["accuracy"] == 0.6 and s["f1"] == round(2 * (2 / 3) * (2 / 3) / (4 / 3), 4)
    assert score([], [])["accuracy"] is None


def test_splitting_by_call_is_stable():
    ids = [f"call-{i}" for i in range(500)]
    test = [i for i in ids if held_out(i)]
    assert 60 < len(test) < 140 and test == [i for i in ids if held_out(i)]


def write_folder(path, rows):
    (path / "audio").mkdir(parents=True)
    lines = []
    for i, (audio, done, call) in enumerate(rows):
        name = f"audio/{i}.flac"
        sf.write(path / name, audio, 16000)
        lines.append(json.dumps({"file_name": name, "endpoint_bool": done, "source": "review", "call_id": call}))
    (path / "metadata.jsonl").write_text("\n".join(lines) + "\n")


def test_benchmark_runs_the_model_like_a_call(tmp_path):
    rng = np.random.default_rng(0)
    speech_like = (rng.standard_normal(16000 * 2) * 0.1).astype(np.float32)
    calls = [f"call-{i}" for i in range(40)]
    test_call = next(c for c in calls if held_out(c))
    train_call = next(c for c in calls if not held_out(c))
    write_folder(tmp_path, [(speech_like, True, test_call), (np.zeros(16000, np.float32), False, train_call)])
    assert len(load_examples(tmp_path)) == 2
    assert [e["call_id"] for e in load_examples(tmp_path, "test")] == [test_call]
    assert [e["call_id"] for e in load_examples(tmp_path, "train")] == [train_call]

    result = benchmark(TurnModel(""), load_examples(tmp_path))
    assert result["model"] == BUNDLED and result["n"] == 2 and result["ms_per_turn"] > 0
    assert set(result["by_source"]) == {"review"}
    assert "| smart-turn-v3.2 | 2 |" in table([result])
    with pytest.raises(FileNotFoundError):
        TurnModel("not-there")


# ── API ───────────────────────────────────────────────────────────────────────

async def test_turn_models_endpoint(models_dir, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.api.main import app

    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    shutil.copy(bundled_onnx(), models_dir / "cod-hi-1.onnx")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/api/turn-models")
    assert r.status_code == 200 and [m["name"] for m in r.json()["models"]] == ["", "cod-hi-1"]


# ── which audio a verdict covered ─────────────────────────────────────────────

def test_the_analyzer_reports_the_end_of_the_audio_it_judged():
    from app.agents.smart_turn import TimedSmartTurn

    judged = []
    analyzer = TimedSmartTurn(on_judged=judged.append)
    analyzer._speech_start_time = 99.0
    chunks = [(100.0 + i * 0.02, np.zeros(320, dtype=np.int16)) for i in range(50)]
    state, metrics = analyzer._process_speech_segment(chunks)
    assert judged == [chunks[-1][0]] and metrics is not None


async def test_the_turn_log_keeps_the_judged_audio_end():
    from pipecat.frames.frames import MetricsFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
    from pipecat.metrics.metrics import TurnMetricsData
    from pipecat.observers.base_observer import FramePushed
    from pipecat.processors.frame_processor import FrameDirection

    from app.core.call_record import CallRecord
    from app.quality.turn_log import TurnLogObserver

    record = CallRecord("c")
    now = {"t": 0.0}
    obs = TurnLogObserver(record, clock=lambda: now["t"])

    async def push(t, frame):
        now["t"] = t
        await obs.on_push_frame(FramePushed(source=None, destination=None, frame=frame, direction=FrameDirection.DOWNSTREAM, timestamp=0))

    record.mark_clock()
    await push(1.2, VADUserStartedSpeakingFrame(start_secs=0.2))
    await push(2.4, VADUserStoppedSpeakingFrame(stop_secs=0.2))
    record.note_judged(record._clock_start + 2.43)  # the analyzer's last chunk
    await push(2.47, MetricsFrame(data=[TurnMetricsData(processor="p", is_complete=True, probability=0.9, e2e_processing_time_ms=10)]))
    obs.close()
    (turn,) = record.turn_log["turns"]
    assert turn["predictions"] == [{"at": 2.47, "complete": True, "p": 0.9, "heard_until": 2.43}]
    assert record.clock_of(record._clock_start + 5) == 5.0 and CallRecord("x").clock_of(1.0) is None


def test_the_training_kit_holds_out_the_same_calls():
    """training/smart_turn/prepare.py can't import the backend, so it carries
    its own copy of the split rule; they must agree or the benchmark's test
    split would include training calls."""
    import hashlib
    from pathlib import Path

    src = (Path(__file__).parents[2] / "training" / "smart_turn" / "prepare.py").read_text()
    ns = {"hashlib": hashlib, "TEST_SHARE": 0.2}
    exec(src[src.index("def held_out"):src.index("def load_ours")], ns)
    ids = [f"call-{i}-{i * 7919}" for i in range(500)]
    assert [ns["held_out"](i) for i in ids] == [held_out(i) for i in ids]
