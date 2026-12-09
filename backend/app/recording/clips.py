"""
Cut clips out of a call recording, on demand.

Nothing is saved per turn: the turn log stores where each turn starts and
ends in the call's FLAC, and a clip is read from the file only when someone
listens to it, labels it or exports it for training.
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Literal

import numpy as np
import soundfile as sf
import soxr

Channel = Literal["caller", "agent", "both"]
_CHANNEL_INDEX = {"caller": 0, "agent": 1}

# Smart Turn listens to at most the last 8 seconds of a turn, at 16 kHz.
MODEL_RATE = 16000


def read_clip(path: Path, start: float, end: float, channel: Channel = "caller", sample_rate: int = MODEL_RATE) -> np.ndarray:
    """float32 samples in [-1, 1] between `start` and `end` seconds, mono
    (one channel, or both mixed), resampled to `sample_rate`."""
    with sf.SoundFile(path) as f:
        rate = f.samplerate
        first = max(0, int(start * rate))
        last = min(f.frames, max(first, int(end * rate)))
        f.seek(first)
        audio = f.read(last - first, dtype="float32", always_2d=True)
    mono = audio.mean(axis=1) if channel == "both" else audio[:, _CHANNEL_INDEX[channel]]
    if rate != sample_rate and len(mono):
        mono = soxr.resample(mono, rate, sample_rate)
    return np.ascontiguousarray(mono, dtype=np.float32)


def duration_secs(path: Path) -> float:
    info = sf.info(str(path))
    return info.frames / info.samplerate if info.samplerate else 0.0


def encode(samples: np.ndarray, sample_rate: int, fmt: Literal["WAV", "FLAC"] = "WAV") -> bytes:
    """16-bit PCM WAV or FLAC bytes, e.g. for the browser or a dataset."""
    buffer = io.BytesIO()
    sf.write(buffer, samples, sample_rate, format=fmt, subtype="PCM_16")
    return buffer.getvalue()
