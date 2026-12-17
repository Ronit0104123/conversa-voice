from dataclasses import asdict

import pytest

from app.evals.runner import RunResult
from app.evals.scenarios import Suite
from scripts.check_voice_latency import combine, meets_target


def report(name, times):
    run = RunResult(name, 1, True, [{"passed": True}], "end_call", 3, [], None, [], times, 20, call_id=name)
    return dict(suite="voice", agent="demo v1", model="voice-model", runs=[asdict(run)])


def suite():
    return Suite(suite="voice", agent_id="demo", scenarios=[dict(id=k, caller="Test") for k in ("a", "b")])


def test_pool_all_turns_including_failures_and_require_strict_target():
    a, b = report("a", [900, 1000, 1100]), report("b", [2500])
    merged = combine(suite(), [a, b])
    assert merged.latency() == {"p50_ms": 1050, "p95_ms": 2500}
    assert meets_target(merged, 1300)
    assert not meets_target(merged, 1050)
    b["runs"][0]["checks"][0]["passed"] = False
    assert not meets_target(combine(suite(), [a, b]), 1300)


def test_incomplete_duplicate_mixed_and_unmeasured_runs_are_rejected():
    a, b = report("a", [900]), report("b", [1000])
    for reports in ([a], [a, b, b], [a, dict(b, agent="demo v2")], [a, report("b", [])],
                    [a, report("b", [True])], [a, report("b", [float("nan")])]):
        with pytest.raises(ValueError):
            combine(suite(), reports)


def test_recording_estimate_includes_short_answers_and_ignores_agent_only_pauses(tmp_path):
    import numpy as np
    import soundfile as sf

    from scripts.check_voice_latency import recording_gaps

    audio = np.zeros((32000, 2), dtype="int16")
    audio[:4000, 1] = 400
    audio[5000:5801, 0] = -500
    audio[6000:6801, 0] = 500
    audio[8400:8800, 0] = 4
    audio[14800:16000, 1] = 400
    audio[26000:28000, 1] = 400
    path = tmp_path / "short.flac"
    sf.write(path, audio, 8000)
    assert recording_gaps(path) == [1000]
