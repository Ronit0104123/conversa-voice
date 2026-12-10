import random

import numpy as np
import pytest

from app.quality import synth_turns as st
from app.quality.turn_bench import load_examples

RATE = 16000


def tone(secs):
    t = np.arange(int(secs * RATE)) / RATE
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def quiet(secs):
    return np.zeros(int(secs * RATE), dtype=np.float32)


def as_pcm(audio):
    return (audio * 32767).astype(np.int16).tobytes()


# Azure's audio for "मेरा address है | मतलब, 12 MG Road": a break after the first
# part, a natural comma pause inside the second.
SPOKEN = np.concatenate([quiet(0.1), tone(0.8), quiet(1.3), tone(0.4), quiet(0.3), tone(0.6), quiet(0.4)])


def test_lines_are_split_at_their_marks():
    assert st.parts(" मेरा address है |मतलब | 12, MG Road ") == ["मेरा address है", "मतलब", "12, MG Road"]
    assert st.clean_lines(["हाँ जी", "मेरा नाम है | ", "| और", "", 5, "a|b"]) == ["हाँ जी", "a | b"]


def test_ssml_puts_a_break_at_each_mark_and_escapes():
    doc = st.ssml("A & B | C", "hi-IN-SwaraNeural", -5)
    assert "A &amp; B<break time=\"1200ms\"/>C" in doc and "rate='-5%'" in doc and "hi-IN-SwaraNeural" in doc


def test_breaks_split_the_speech_but_natural_pauses_dont():
    pieces = st.split_speech(SPOKEN)
    assert [round(len(p) / RATE, 1) for p in pieces] == [0.8, 1.3]  # 0.4 + 0.3 pause + 0.6
    assert st.split_speech(quiet(1.0)) == []


def test_a_turn_end_at_every_break_and_at_the_end():
    rng = random.Random(1)
    ends = st.turn_ends([tone(0.8), tone(1.3)], rng)
    assert [done for _, done in ends] == [False, True]
    assert len(ends[0][0]) / RATE == pytest.approx(0.5 + 0.8 + 0.2)
    pause = len(ends[1][0]) / RATE - (0.5 + 0.8 + 1.3 + 0.2)
    assert st.PAUSE_SECS[0] <= pause <= st.PAUSE_SECS[1]
    long = st.turn_ends([tone(9.0)], rng)[0][0]
    assert len(long) == 8 * RATE  # the model hears the last 8 s


def test_examples_from_one_line_stay_together():
    spoken = st.Spoken(7, "मेरा address है | मतलब, 12 MG Road", "hi-IN-MadhurNeural", 5, as_pcm(SPOKEN))
    rows = st.examples(spoken, seed=3)
    assert [r["endpoint_bool"] for r in rows] == [False, True]
    assert {r["call_id"] for r in rows} == {"synth-3-00007"}
    assert rows[0]["text"] == "मेरा address है" and rows[1]["text"] == "मेरा address है मतलब, 12 MG Road"
    assert rows[0]["audio"].dtype == np.float32 and np.abs(rows[0]["audio"]).max() <= 1
    again = st.examples(spoken, seed=3)  # the same noise every run
    assert all(np.array_equal(a["audio"], b["audio"]) for a, b in zip(rows, again))
    # Azure didn't pause where the line asked: no examples rather than wrong ones.
    assert st.examples(st.Spoken(8, "a | b | c", "v", 0, as_pcm(SPOKEN)), seed=3) == []


def test_degrading_adds_noise_and_keeps_the_length():
    rng = random.Random(2)
    clean = np.concatenate([quiet(0.5), tone(1.0)])
    for phone in (False, True):
        out = st.degrade(clean, rng, phone)
        assert len(out) == len(clean) and out.dtype == np.float32
        assert np.abs(out[: RATE // 4]).max() > 0  # the silence isn't digital silence any more


def test_written_dataset_loads_in_the_benchmark(tmp_path):
    spoken = st.Spoken(0, "मेरा address है | मतलब, 12 MG Road", "hi-IN-MadhurNeural", 0, as_pcm(SPOKEN))
    counts = st.write(st.examples(spoken), tmp_path)
    assert counts == {"examples": 2, "complete": 1, "incomplete": 1}
    loaded = load_examples(tmp_path)
    assert [r["endpoint_bool"] for r in loaded] == [False, True] and loaded[0]["source"] == "synthetic"
    assert loaded[0]["language"] == "hin" and (tmp_path / "README.md").is_file()


def test_voices_take_turns():
    got = st.assign_voices(4, ["a", "b", "c"], seed=1)
    assert [v for v, _ in got] == ["a", "b", "c", "a"] and all(st.RATES[0] <= r <= st.RATES[1] for _, r in got)


def test_breaks_that_end_a_sentence_give_no_not_done_clip():
    assert st.prefixes("मेरा address है | मतलब | 12, MG Road") == ["मेरा address है", "मेरा address है मतलब"]
    assert st.prefixes("हाँ जी") == []
    prompt = st.check_prompt(["Product बदलना है", "मेरा नाम है"])
    assert "1. Product बदलना है\n2. मेरा नाम है" in prompt
    spoken = st.Spoken(7, "मेरा address है | मतलब, 12 MG Road", "hi-IN-MadhurNeural", 5, as_pcm(SPOKEN))
    assert [r["endpoint_bool"] for r in st.examples(spoken, seed=3, unfinished=[False])] == [True]
    assert [r["endpoint_bool"] for r in st.examples(spoken, seed=3, unfinished=[True])] == [False, True]
