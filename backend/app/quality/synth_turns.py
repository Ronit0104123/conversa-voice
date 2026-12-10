"""
Synthetic Hinglish turn ends for Smart Turn, before there are enough
reviewed calls to train on.

An LLM writes what callers say on calls with an online store, marking where
a caller pauses mid-thought ("मेरा address है | मतलब | 12, MG Road").
Azure speaks each line in one of its hi-IN voices with a long break at
every mark, so the words before a break keep the tone of a sentence that
isn't over. Each break gives a "not done" example (the audio up to it) and
the whole line a "done" one. The LLM marks some breaks after a complete
sentence ("Product बदलना है | क्योंकि…") despite being told not to, and the
model is right to call those done, so a second pass (CHECK_PROMPT) keeps
only the breaks where a listener would clearly wait for more.

Clips are cut the way the model hears a call (app/quality/dataset.py):
0.5 s before the speech, at most the last 8 s, ending at the VAD stop
(0.2 s after the speech). The breaks are shortened to ordinary pauses, and
background noise, a random level and, on some clips, phone bandwidth make
the audio less clean than a TTS voice is.

Synthetic voices pause more evenly than people do, so this is a start: the
held-out real calls are the test that counts.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

import numpy as np
import soxr

from app.quality.dataset import LANGUAGE, MODEL_WINDOW_SECS, PRE_SPEECH_SECS
from app.recording.clips import MODEL_RATE, encode

PAUSE = "|"
BREAK_MS = 1200  # long enough to find again in the audio
MIN_BREAK_SECS = 0.9  # natural pauses at commas are well under this
QUIET_DB = -50.0  # Azure's breaks are digital silence
FRAME = MODEL_RATE // 100  # 10 ms
VAD_STOP_SECS = 0.2  # TurnTakingConfig.vad_stop_secs default
PAUSE_SECS = (0.25, 0.7)  # a shortened break
RATES = (-8, 15)  # prosody rate, percent
SNR_DB = (18.0, 40.0)
GAIN_DB = (-9.0, 0.0)
PHONE_SHARE = 0.5
PHONE_RATE = 8000

SCENARIOS = [
    "confirming a cash-on-delivery order: yes, no, a change of mind, asking the amount",
    "giving or correcting a delivery address: house number, street, landmark, area, city, pincode",
    "asking where an order is, or when it will arrive",
    "asking to cancel, return or exchange a product",
    "a payment question: UPI, COD charges, a refund",
    "saying a name, a phone number or an order number",
    "moving a delivery to another day or time",
    "being busy or unsure: call later, ask someone at home, didn't order this",
]

PROMPT = """Write {n} different things a caller might say in one turn on a phone call with the voice agent of an Indian online store. Topic: {scenario}.

Write them the way people in India talk on the phone: Hinglish, Hindi words in Devanagari, English words in Latin script, numbers as digits. Vary the length (2 to 25 words) and the tone. Prefer wording that doesn't mark the speaker's gender.

In about two thirds of them, mark with " | " each place (one or two per line) where the caller pauses mid-thought and then goes on: after a filler (मतलब, वो, उम्म, ना, like), after a conjunction (और, लेकिन, तो, क्योंकि), before a number, between the parts of an address, after "मेरा नाम है". Mark only places where the sentence is clearly not finished yet: never after a complete sentence, never at the end.

Return JSON: {{"lines": ["...", "..."]}}"""

CHECK_PROMPT = """Each item is the start of what a caller said on a phone call to an online store, cut where they paused. For each one, decide whether a listener would clearly wait for more because the sentence isn't finished: it stops after a filler, a conjunction, "मेरा नाम है", or half a number or address. Answer false if it could be a complete thing to say, even a short one ("Product बदलना है", "हाँ जी", "Address confirm करना है").

Return JSON: {{"unfinished": [true, false, ...]}}, one answer per item, in order.

Items:
{items}"""
CHECK_BATCH = 40


# ── Text ──────────────────────────────────────────────────────────────────────
def parts(line: str) -> List[str]:
    """A line split at its pause marks."""
    return [p.strip() for p in line.split(PAUSE) if p.strip()]


def clean_lines(lines: Iterable[Any]) -> List[str]:
    """The LLM's lines, without empty or malformed ones (a mark at the end)."""
    out = []
    for line in lines:
        if not isinstance(line, str) or not parts(line):
            continue
        if line.strip().endswith(PAUSE) or line.strip().startswith(PAUSE):
            continue
        out.append(" | ".join(parts(line)))
    return out


def prefixes(line: str) -> List[str]:
    """What the caller has said at each break."""
    p = parts(line)
    return [" ".join(p[: k + 1]) for k in range(len(p) - 1)]


def check_prompt(items: Sequence[str]) -> str:
    return CHECK_PROMPT.format(items="\n".join(f"{i}. {text}" for i, text in enumerate(items, 1)))


def ssml(line: str, voice: str, rate: int) -> str:
    pause = f'<break time="{BREAK_MS}ms"/>'
    body = pause.join(escape(p) for p in parts(line))
    return f"<speak version='1.0' xml:lang='hi-IN'><voice name='{voice}'><prosody rate='{rate:+d}%'>{body}</prosody></voice></speak>"


# ── Audio ─────────────────────────────────────────────────────────────────────
def pcm_to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0


def _quiet_frames(audio: np.ndarray) -> np.ndarray:
    frames = audio[: len(audio) // FRAME * FRAME].reshape(-1, FRAME)
    return 20 * np.log10(np.sqrt((frames**2).mean(axis=1)) + 1e-9) < QUIET_DB


def split_speech(audio: np.ndarray) -> List[np.ndarray]:
    """The speech between the breaks, without the silence around it."""
    quiet = _quiet_frames(audio)
    loud = np.flatnonzero(~quiet)
    if not len(loud):
        return []
    first, last = loud[0], loud[-1] + 1
    pieces, start, i = [], first, first
    while i < last:
        if quiet[i]:
            j = i
            while j < last and quiet[j]:
                j += 1
            if (j - i) * FRAME >= MIN_BREAK_SECS * MODEL_RATE:
                pieces.append(audio[start * FRAME : i * FRAME])
                start = j
            i = j
        else:
            i += 1
    pieces.append(audio[start * FRAME : last * FRAME])
    return pieces


def _silence(secs: float) -> np.ndarray:
    return np.zeros(int(secs * MODEL_RATE), dtype=np.float32)


def model_clip(speech: np.ndarray) -> np.ndarray:
    """What Smart Turn hears at the VAD stop: 0.5 s before, at most 8 s."""
    clip = np.concatenate([_silence(PRE_SPEECH_SECS), speech, _silence(VAD_STOP_SECS)])
    return clip[-int(MODEL_WINDOW_SECS * MODEL_RATE) :]


def turn_ends(pieces: Sequence[np.ndarray], rng: random.Random) -> List[Tuple[np.ndarray, bool]]:
    """("not done") at every break, then ("done") at the end of the line."""
    out, spoken = [], pieces[0]
    for piece in pieces[1:]:
        out.append((model_clip(spoken), False))
        spoken = np.concatenate([spoken, _silence(rng.uniform(*PAUSE_SECS)), piece])
    out.append((model_clip(spoken), True))
    return out


def degrade(audio: np.ndarray, rng: random.Random, phone: bool) -> np.ndarray:
    """A random level, phone bandwidth if `phone`, and background noise."""
    out = audio * 10 ** (rng.uniform(*GAIN_DB) / 20)
    if phone:
        out = soxr.resample(soxr.resample(out, MODEL_RATE, PHONE_RATE), PHONE_RATE, MODEL_RATE)[: len(audio)]
    level = np.sqrt(np.mean(out[np.abs(out) > 1e-4] ** 2)) if np.any(np.abs(out) > 1e-4) else 0.01
    noise = np.random.default_rng(rng.getrandbits(32)).normal(0, level * 10 ** (-rng.uniform(*SNR_DB) / 20), len(out))
    return np.clip(out + noise, -1, 1).astype(np.float32)


# ── Dataset ───────────────────────────────────────────────────────────────────
@dataclass
class Spoken:
    """One line as Azure spoke it."""

    index: int
    line: str
    voice: str
    rate: int
    pcm: bytes


def examples(spoken: Spoken, seed: int = 0, unfinished: Optional[Sequence[bool]] = None) -> List[Dict[str, Any]]:
    """A line's turn ends, as audiofolder rows with their audio; none when
    the audio doesn't have the breaks the line asked for. `unfinished`, one
    per break: a break that isn't clearly mid-sentence gives no "not done"
    clip (the line's "done" clip still has the pause in it)."""
    rng = random.Random(f"{seed}:{spoken.index}")
    pieces = split_speech(pcm_to_float(spoken.pcm))
    if len(pieces) != len(parts(spoken.line)):
        return []
    phone = rng.random() < PHONE_SHARE
    call_id = f"synth-{seed}-{spoken.index:05d}"  # one line, one "call": the split keeps its clips together
    rows = []
    for n, (clip, done) in enumerate(turn_ends(pieces, rng)):
        if not done and unfinished is not None and not unfinished[n]:
            continue
        rows.append(
            {
                "file_name": f"audio/{call_id}-{n}.flac",
                "endpoint_bool": done,
                "source": "synthetic",
                "language": LANGUAGE,
                "call_id": call_id,
                "text": " ".join(parts(spoken.line)[: n + 1]),
                "voice": spoken.voice,
                "phone": phone,
                "audio": degrade(clip, rng, phone),
            }
        )
    return rows


README = """# Synthetic Hinglish turn ends (app/quality/synth_turns.py)

Lines an LLM wrote for callers of an online store, spoken by Azure hi-IN
voices. `endpoint_bool` is false at a mid-thought pause, true at the end of
the line. Same format as a Smart Turn export from the Review page: train
with training/smart_turn, benchmark with scripts/benchmark_smart_turn.py.
"""


def write(rows: Iterable[Dict[str, Any]], out: Path) -> Dict[str, Any]:
    """audio/*.flac and metadata.jsonl under `out`."""
    (out / "audio").mkdir(parents=True, exist_ok=True)
    lines, counts = [], {"examples": 0, "complete": 0, "incomplete": 0}
    for row in rows:
        (out / row["file_name"]).write_bytes(encode(row["audio"], MODEL_RATE, "FLAC"))
        lines.append(json.dumps({k: v for k, v in row.items() if k != "audio"}, ensure_ascii=False))
        counts["examples"] += 1
        counts["complete" if row["endpoint_bool"] else "incomplete"] += 1
    (out / "metadata.jsonl").write_text("\n".join(lines) + ("\n" if lines else ""))
    (out / "README.md").write_text(README)
    return counts


def assign_voices(count: int, voices: Sequence[str], seed: int = 0) -> List[Tuple[str, int]]:
    """A voice and a speaking rate for each line, the voices in turn."""
    rng = random.Random(seed)
    return [(voices[i % len(voices)], rng.randint(*RATES)) for i in range(count)]


def read_lines(path: Path) -> Optional[List[str]]:
    return json.loads(path.read_text()) if path.is_file() else None
