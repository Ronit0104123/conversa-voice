"""
Benchmark Smart Turn models on labelled turn ends (a Smart Turn dataset
export), before an agent switches to a new model.

Each model runs through Pipecat's own analyzer (`_predict_endpoint`: last
8 s, Whisper features, ONNX), so the numbers are what calls would get.

The two mistakes are scored separately because they cost differently:
  cut_off_rate  "done" when the caller wasn't: the agent talks over them
  late_rate     "not done" when they were: the caller waits for the wait cap
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import soundfile as sf

from app.agents.turn_models import BUNDLED, resolve

THRESHOLD = 0.5  # Pipecat's: probability > 0.5 means done
TEST_SHARE = 0.2


def held_out(call_id: str, share: float = TEST_SHARE) -> bool:
    """Whether a call is in the test split. Splitting by call keeps one
    caller's voice out of both sides; training/smart_turn/prepare.py uses
    the same rule."""
    return int(hashlib.sha1(call_id.encode()).hexdigest()[:8], 16) % 1000 < share * 1000


def load_examples(folder: Path, split: str = "all") -> List[Dict[str, Any]]:
    """Rows of an audiofolder's metadata.jsonl, with the audio (16 kHz float32).
    `split`: all | test (held-out calls only) | train."""
    rows = []
    for line in (folder / "metadata.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if split != "all" and held_out(row.get("call_id") or row["file_name"]) != (split == "test"):
            continue
        audio, rate = sf.read(folder / row["file_name"], dtype="float32")
        if rate != 16000:
            raise ValueError(f"{row['file_name']}: {rate} Hz, expected 16000")
        rows.append({**row, "audio": audio if audio.ndim == 1 else audio.mean(axis=1)})
    return rows


class TurnModel:
    """One ONNX model behind Pipecat's analyzer. `name` "" = the bundled one."""

    def __init__(self, name_or_path: str = ""):
        from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

        path = name_or_path if name_or_path.endswith(".onnx") else resolve(name_or_path)
        if name_or_path and path is None:
            raise FileNotFoundError(f"No Smart Turn model named {name_or_path!r}")
        self.name = Path(path).stem if path else BUNDLED
        self._analyzer = LocalSmartTurnAnalyzerV3(smart_turn_model_path=path)

    def probability(self, audio: np.ndarray) -> float:
        return float(self._analyzer._predict_endpoint(audio)["probability"])


def score(probabilities: Iterable[float], labels: Iterable[bool], threshold: float = THRESHOLD) -> Dict[str, Any]:
    pairs = list(zip(probabilities, labels))
    done = [p > threshold for p, _ in pairs]
    complete = [y for _, y in pairs]
    n_complete = sum(complete)
    n_incomplete = len(pairs) - n_complete
    cut = sum(d and not y for d, y in zip(done, complete))
    late = sum(not d and y for d, y in zip(done, complete))
    tp = sum(d and y for d, y in zip(done, complete))
    precision = tp / sum(done) if any(done) else None
    recall = tp / n_complete if n_complete else None
    return {
        "n": len(pairs),
        "complete": n_complete,
        "incomplete": n_incomplete,
        "accuracy": round((len(pairs) - cut - late) / len(pairs), 4) if pairs else None,
        "cut_off_rate": round(cut / n_incomplete, 4) if n_incomplete else None,
        "late_rate": round(late / n_complete, 4) if n_complete else None,
        "f1": round(2 * precision * recall / (precision + recall), 4) if precision and recall else None,
    }


def benchmark(model: TurnModel, examples: List[Dict[str, Any]], threshold: float = THRESHOLD) -> Dict[str, Any]:
    started = time.perf_counter()
    probs = [model.probability(ex["audio"]) for ex in examples]
    elapsed = time.perf_counter() - started
    labels = [bool(ex["endpoint_bool"]) for ex in examples]
    by_source: Dict[str, Any] = {}
    for source in sorted({ex.get("source") or "unknown" for ex in examples}):
        idx = [i for i, ex in enumerate(examples) if (ex.get("source") or "unknown") == source]
        by_source[source] = score([probs[i] for i in idx], [labels[i] for i in idx], threshold)
    return {
        "model": model.name,
        "threshold": threshold,
        **score(probs, labels, threshold),
        "ms_per_turn": round(elapsed / len(examples) * 1000, 1) if examples else None,
        "by_source": by_source,
    }


def compare(models: List[str], examples: List[Dict[str, Any]], threshold: float = THRESHOLD) -> List[Dict[str, Any]]:
    return [benchmark(TurnModel(m), examples, threshold) for m in models]


def table(results: List[Dict[str, Any]]) -> str:
    """Markdown, for a terminal or a PR."""

    def pct(v: Optional[float]) -> str:
        return "–" if v is None else f"{v * 100:.1f}%"

    lines = [
        "| model | turns | accuracy | cut off (of not-done) | late (of done) | F1 | ms/turn |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['model']} | {r['n']} | {pct(r['accuracy'])} | {pct(r['cut_off_rate'])} | {pct(r['late_rate'])} | "
            f"{'–' if r['f1'] is None else r['f1']} | {r['ms_per_turn']} |"
        )
        for source, s in r["by_source"].items():
            lines.append(f"| &nbsp;&nbsp;{source} | {s['n']} | {pct(s['accuracy'])} | {pct(s['cut_off_rate'])} | {pct(s['late_rate'])} | | |")
    return "\n".join(lines)
