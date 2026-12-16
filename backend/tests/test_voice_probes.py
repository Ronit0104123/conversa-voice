"""Known PCM and fake call records, no network or model keys."""
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.voice_stress import CASES, RATE, Probe, audio_for, diagnose


def report(case, heard="", turns=(), spans=(), interrupted=False):
    record = SimpleNamespace(
        has_stage=lambda _: False,
        transcript=[{"role": "user", "text": heard}, {"role": "assistant", "interrupted": interrupted}],
        turn_log={"turns": list(turns), "agent_speech": spans},
        flags=[],
    )
    return diagnose(CASES[case], record, CASES[case].overlap, 1.0)


def test_silence_is_an_explicit_case():
    assert audio_for(CASES["silence"], {}) == bytes(RATE * 4)
    assert report("silence")["issues"] == []
    assert report("silence", "hallucination")["issues"] == ["false_transcript"]
    with pytest.raises(ValueError, match="no speech"):
        audio_for(Probe(("a",)), {"a": bytes(100)})


@pytest.mark.parametrize("gap", [0, 0.45, 1.6])
def test_gap_excludes_tts_padding(gap):
    clips = {"a": np.array([0, 0, -2000, 500, 0], dtype="<i2").tobytes()}
    buf = np.frombuffer(audio_for(Probe(("a", "a"), gap=gap), clips), dtype="<i2")
    assert len(buf) == 4 + round(RATE * gap)
    assert buf[:2].tolist() == buf[-2:].tolist() == [-2000, 500]
    assert not buf[2:-2].any()


def test_noise_is_repeatable_and_resampling_preserves_duration():
    clips = {"a": np.full(RATE, 1000, dtype="<i2").tobytes()}
    noisy = Probe(("a",), snr_db=0)
    audio = audio_for(noisy, clips)
    assert audio == audio_for(noisy, clips)
    assert np.std(np.frombuffer(audio, dtype="<i2")) == pytest.approx(1000, rel=0.03)
    assert len(audio_for(Probe(("a",), narrowband=True), clips)) == RATE * 2


def test_last_fragment_needs_a_reply_and_address_must_match():
    heard = " ".join(CASES["clean"].parts).replace("Park", "Path")
    result = report("clean", heard, [{"reply": [2, 3]}, {"speech": [[4, 5]]}])
    assert result["issues"] == ["split_turn", "no_reply_within_window", "entity_mismatch"]


def test_real_interruption_and_backchannel_are_different():
    assert "backchannel_interrupted_agent" in report("backchannel", interrupted=True)["issues"]
    result = report("barge_in", " ".join(CASES["barge_in"].parts),
                    [{"barge_in": True, "reply": [5, 6]}], [[0.1, 2.3], [5, 6]])
    assert result["stop_ms"] == 1300
    assert result["issues"] == ["slow_interruption"]


@pytest.mark.parametrize("turns,issue", [([], "no_speech_detected"), ([{"speech": [[1, 2]]}], "no_transcript")])
def test_missing_speech_and_missing_transcript_are_distinct(turns, issue):
    assert issue in report("numeric", turns=turns)["issues"]
