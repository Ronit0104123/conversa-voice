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


def test_simulated_line_pairs_actual_sounds_across_pauses_and_keeps_unanswered_lines():
    import numpy as np

    from app.evals.voice.transport import LineTiming

    timing = LineTiming()
    sound = np.array([0, 1, -32768, 300, 0, 0], dtype="<i2").tobytes()
    timing.begin(False)  # hello over the greeting
    timing.sent(sound, 1000, 0.0)
    timing.played(sound, 1000, 0.4)
    assert timing.gaps_ms == []
    timing.begin(True)
    timing.sent(sound, 1000, 1.0)
    timing.played(sound, 1000, 1.2)
    timing.sent(sound, 1000, 2.0)  # caller resumed after an internal pause
    timing.sent(bytes(40), 1000, 2.1)
    timing.played(bytes(40), 2000, 2.2)
    timing.played(sound, 2000, 3.0)  # 3.001 - 2.004 seconds
    timing.played(sound, 2000, 3.2)
    timing.begin(True)
    timing.sent(sound, 1000, 4.0)
    assert timing.gaps_ms == [997.0, None]


def test_strict_line_target_requires_complete_audible_replies_and_both_medians():
    merged = combine(suite(), [report("a", [800]), report("b", [900])])
    a, b = merged.runs
    assert meets_target(merged, 1300)  # legacy reports are still usable
    assert not meets_target(merged, 1300, require_line=True)
    a.line_gaps_ms, b.line_gaps_ms = [1100], [1500]
    assert not meets_target(merged, 1300, require_line=True)
    b.line_gaps_ms = [1200, None]
    assert not meets_target(merged, 1300, require_line=True)
    b.line_gaps_ms = [1200]
    assert meets_target(merged, 1300, require_line=True)
    b.agent_latencies_ms = [2000]
    assert not meets_target(merged, 1300, require_line=True)
