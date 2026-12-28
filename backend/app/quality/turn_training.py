"""
Retrain Smart Turn's decision on an agent's own calls, and benchmark it.

Labels. Every pause Smart Turn judged on a recorded call is labelled by what
the caller did next: they went on within RESUME_SECS (not finished), or the
agent answered and they didn't (finished). A reviewer's answer wins. Pauses
that are neither are left out.

Split. By caller, never by pause: whole callers are held out, so the model is
always scored on people (or, for test calls, voices and scripts) it has not
heard. Which callers are held out depends only on their ids.

Training. The audio encoder stays as it is. On its 384-number summary of the
audio a small network learns a correction to the bundled model's own score, on
the training callers plus public Smart Turn clips, which keep it from
forgetting everyone else. It is numpy on a CPU; most of the time goes into
encoding the audio (about 0.2 s a pause). The result is an ordinary Smart Turn ONNX file.

Gate. The new model must, against the model it would replace:
  1. be more accurate on at least MIN_UNHEARD held-out callers, with the 95%
     interval of the gain (bootstrap over callers) above zero. Callers, not
     calls: one person's calls are alike, and counting them as separate
     evidence passed a model that had only been good for two of three voices;
  2. not cut off more of them;
  3. lose at most MAX_PUBLIC_LOSS on each language's public test clips.
app/agents/turn_models.py refuses to run a model that didn't pass.

Accuracy is balanced: the mean of the share of finished and of unfinished
pauses judged right, so it can't be won by always giving one answer.
"""
from __future__ import annotations

import hashlib
import json
import math
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

import numpy as np

from app.agents.turn_models import BUNDLED, resolve, sha256
from app.quality.labels import ENDPOINT_FLAGS
from app.quality.turn_log import heard_until, on_recording_clock
from app.quality.turn_model import MODEL_WINDOW_SECS, PRE_SPEECH_SECS, THRESHOLD, TurnModel
from app.recording.sync import window_to_file

RESUME_SECS = 1.5
TEST_SHARE = 0.2
MIN_TEST_CALLERS = 3  # to run the benchmark at all
MIN_UNHEARD = 10  # to pass it
MIN_TRAIN = 200  # pauses
MIN_TEST = 100
MAX_PUBLIC_LOSS = 0.01
# Chosen by leave-one-voice-out validation on training callers only.
HIDDEN, L2, PUBLIC_WEIGHT, STEPS, RATE = 32, 0.03, 6.0, 500, 0.003
_SUMMARY = "sum_1_DequantizeLinear_Output"  # the encoder's pooled output
_LOGIT = "linear_28_DequantizeLinear_Output"  # the bundled model's score

Example = Dict[str, Any]


# ── labels ────────────────────────────────────────────────────────────────────

def examples(call: Dict[str, Any]) -> List[Example]:
    """One row per judged pause of a call: its audio window and its label."""
    log = call.get("turn_log") or {}
    if not on_recording_clock(log):
        return []
    turns = log.get("turns") or []
    runs = sorted(tuple(s) for t in turns for s in t.get("speech") or [])
    agent = log.get("agent_speech") or []
    reviewed = {
        (label["turn"], round(label["decision_at"], 3)): label["answer"] == "complete"
        for label in call.get("labels") or []
        if label.get("flag") in ENDPOINT_FLAGS and label.get("answer") in ("complete", "incomplete") and label.get("decision_at") is not None
    }
    out = []
    for turn in turns:
        for verdict in (turn.get("predictions") or []) if turn.get("speech") else []:
            at = heard_until(turn, verdict["at"])
            human = reviewed.get((turn["index"], round(verdict["at"], 3)))
            done = human if human is not None else _what_happened(at, runs, agent)
            if done is None:
                continue
            window = [max(0.0, turn["speech"][0][0] - PRE_SPEECH_SECS, at - MODEL_WINDOW_SECS), at]
            out.append({
                "call_id": call["id"], "turn": turn["index"], "complete": done,
                "source": "outcome" if human is None else "review",
                "file_window": window_to_file(window, (call.get("recording") or {}).get("sync")),
            })
    return out


def _what_happened(at: float, runs: Sequence, agent: Sequence) -> Optional[bool]:
    before = [r for r in runs if r[0] < at - 0.05]
    if not before:
        return None
    if any(r[0] < at and r[1] > at + 0.1 for r in runs):
        return False  # still talking
    stopped = min(max(r[1] for r in before), at)
    resumed = min((r[0] for r in runs if r[0] >= at - 0.05), default=None)
    if resumed is not None and resumed - stopped <= RESUME_SECS:
        return False
    answered = any(a[0] > stopped - 0.3 and (resumed is None or a[0] < resumed) for a in agent)
    return True if answered else None


def load_audio(rows: Iterable[Example], path_of: Callable[[str], Optional[Path]]) -> List[Example]:
    """The rows whose recording exists, with the caller's audio as the model hears it."""
    import soundfile as sf
    import soxr

    out, current, audio, rate = [], None, None, 0
    for row in rows:
        if row["call_id"] != current:
            current, path = row["call_id"], path_of(row["call_id"])
            audio = None
            if path is not None and path.exists():
                audio, rate = sf.read(str(path), dtype="float32", always_2d=True)
        if audio is None:
            continue
        start, end = row["file_window"]
        clip = audio[int(max(0.0, start) * rate): int(end * rate), 0]
        if len(clip) < 0.2 * rate:
            continue
        out.append({**row, "audio": clip.copy() if rate == 16000 else soxr.resample(clip, rate, 16000)})
    return out


# ── split ─────────────────────────────────────────────────────────────────────

def held_out(callers: Iterable[str]) -> List[str]:
    """The callers kept for the benchmark: the same ones for the same callers."""
    order = sorted(set(callers), key=lambda c: hashlib.sha1(c.encode()).hexdigest())
    return order[: max(MIN_TEST_CALLERS, min(MIN_UNHEARD, len(order) // 2), math.ceil(TEST_SHARE * len(order)))]


# ── the model ─────────────────────────────────────────────────────────────────

def _bundled_path() -> str:
    from importlib import resources

    return str(resources.files("pipecat.audio.turn.smart_turn.data").joinpath("smart-turn-v3.2-cpu.onnx"))


class Encoder:
    """The bundled model's audio summary (384 numbers) and its own score."""

    def __init__(self) -> None:
        import onnx
        from onnx import TensorProto, helper

        graph = onnx.load(_bundled_path())
        for name in (_SUMMARY, _LOGIT):
            graph.graph.output.append(helper.make_tensor_value_info(name, TensorProto.FLOAT, None))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "encoder.onnx"
            onnx.save(graph, str(path))
            self._model = TurnModel(path=str(path))
        session, self._last = self._model._analyzer._session, None
        outer = self

        class Tap:
            def run(self, _names, feed):
                probability, summary, logit = session.run(None, feed)
                outer._last = np.r_[summary[0], logit[0]].astype(np.float32)
                return [probability]

        self._model._analyzer._session = Tap()

    def __call__(self, audio: np.ndarray) -> np.ndarray:
        self._model.probability(audio)
        return self._last


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(z, -30, 30)))


def train(own: np.ndarray, own_done: np.ndarray, public: np.ndarray, public_done: np.ndarray, seed: int = 0) -> Dict[str, np.ndarray]:
    """Fit the correction. Rows are Encoder outputs; the correction starts at
    zero, so training starts from the bundled model's own answers."""
    rows = np.vstack([own, public]).astype(np.float64)
    done = np.concatenate([own_done, public_done]).astype(np.float64)

    def weights(y: np.ndarray, share: float) -> np.ndarray:
        return share * np.where(y == 1, 0.5 / max(y.sum(), 1), 0.5 / max((1 - y).sum(), 1))

    weight = np.concatenate([weights(own_done.astype(float), 1.0), weights(public_done.astype(float), PUBLIC_WEIGHT if len(public) else 0.0)])
    weight /= weight.sum()
    summary, base = rows[:, :-1], rows[:, -1]
    mean, std = summary.mean(0), summary.std(0) + 1e-3
    x = (summary - mean) / std
    rng = np.random.default_rng(seed)
    params = [rng.normal(0, 1 / math.sqrt(x.shape[1]), (x.shape[1], HIDDEN)), np.zeros(HIDDEN), np.zeros(HIDDEN), np.zeros(1)]
    first, second = [np.zeros_like(p) for p in params], [np.zeros_like(p) for p in params]
    for step in range(1, STEPS + 1):  # Adam, full batch
        hidden = np.maximum(x @ params[0] + params[1], 0)
        error = weight * (_sigmoid(base + hidden @ params[2] + params[3]) - done)
        back = np.outer(error, params[2]) * (hidden > 0)
        grads = [x.T @ back + L2 * params[0], back.sum(0), hidden.T @ error + L2 * params[2], np.array([error.sum()])]
        for i, grad in enumerate(grads):
            first[i] = 0.9 * first[i] + 0.1 * grad
            second[i] = 0.999 * second[i] + 0.001 * grad**2
            params[i] = params[i] - RATE * (first[i] / (1 - 0.9**step)) / (np.sqrt(second[i] / (1 - 0.999**step)) + 1e-8)
    names = ("w1", "b1", "w2", "b2")
    return {"mean": mean, "std": std, **dict(zip(names, params))}


def predict(head: Optional[Dict[str, np.ndarray]], rows: np.ndarray) -> np.ndarray:
    if head is None:  # the bundled model
        return _sigmoid(rows[:, -1])
    hidden = np.maximum((rows[:, :-1] - head["mean"]) / head["std"] @ head["w1"] + head["b1"], 0)
    return _sigmoid(rows[:, -1] + hidden @ head["w2"] + head["b2"])


def export(head: Dict[str, np.ndarray], path: Path) -> None:
    """The bundled model with the correction added before its final sigmoid."""
    import onnx
    from onnx import helper, numpy_helper

    model = onnx.load(_bundled_path())
    graph = model.graph
    final = graph.node[-1]
    if final.op_type != "Sigmoid" or list(final.input) != [_LOGIT]:
        raise ValueError("Pipecat's bundled Smart Turn has a different layout; check turn_training.py against it")
    output = final.output[0]
    graph.node.remove(final)
    tensors = {**head, "w2": head["w2"].reshape(-1, 1)}
    graph.initializer.extend(numpy_helper.from_array(np.asarray(v, dtype=np.float32), f"own_{k}") for k, v in tensors.items())
    graph.node.extend([
        helper.make_node("Sub", [_SUMMARY, "own_mean"], ["own_centred"]),
        helper.make_node("Div", ["own_centred", "own_std"], ["own_x"]),
        helper.make_node("Gemm", ["own_x", "own_w1", "own_b1"], ["own_h"]),
        helper.make_node("Relu", ["own_h"], ["own_relu"]),
        helper.make_node("Gemm", ["own_relu", "own_w2", "own_b2"], ["own_correction"]),
        helper.make_node("Add", [_LOGIT, "own_correction"], ["own_logit"]),
        helper.make_node("Sigmoid", ["own_logit"], [output]),
    ])
    onnx.checker.check_model(model)
    path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, str(path))


def load_head(path: Optional[str]) -> Optional[Dict[str, np.ndarray]]:
    """The correction inside an exported model; None for the bundled one."""
    import onnx
    from onnx import numpy_helper

    if path is None:
        return None
    head = {t.name[4:]: numpy_helper.to_array(t) for t in onnx.load(path).graph.initializer if t.name.startswith("own_")}
    return {**head, "w2": head["w2"].reshape(-1)}


# ── benchmark and gate ────────────────────────────────────────────────────────

def score(probability: np.ndarray, done: np.ndarray) -> Dict[str, Any]:
    said, done = np.asarray(probability) > THRESHOLD, np.asarray(done).astype(bool)
    cut, late = float(said[~done].mean()), float((~said[done]).mean())
    return {
        "pauses": len(done), "finished": int(done.sum()),
        "balanced_accuracy": round(1 - (cut + late) / 2, 4), "cut_off_rate": round(cut, 4), "late_rate": round(late, 4),
    }


def gain_interval(old: np.ndarray, new: np.ndarray, done: np.ndarray, callers: Sequence[str], rounds: int = 2000) -> List[float]:
    """95% interval of the gain in balanced accuracy, resampling whole callers
    (pauses of one caller aren't independent)."""
    done = np.asarray(done).astype(bool)
    ids = {c: i for i, c in enumerate(dict.fromkeys(callers))}
    index = np.array([ids[c] for c in callers])

    def per_caller(mask: np.ndarray) -> np.ndarray:
        return np.bincount(index[mask], minlength=len(ids)).astype(float)

    old_right, new_right = (np.asarray(old) > THRESHOLD) == done, (np.asarray(new) > THRESHOLD) == done
    diff = [(per_caller(new_right & g) - per_caller(old_right & g), per_caller(g)) for g in (done, ~done)]
    draws = np.random.default_rng(0).multinomial(len(ids), np.full(len(ids), 1 / len(ids)), size=rounds)
    gains = sum((draws @ d) / np.maximum(draws @ n, 1) for d, n in diff) / 2
    return [round(float(v), 4) for v in np.percentile(gains, [2.5, 97.5])]


def gate(own_old: Dict, own_new: Dict, interval: Sequence[float], public: Dict[str, Dict[str, Dict]], train_pauses: int, unheard: int) -> Dict[str, Any]:
    checks = {
        "enough_data": train_pauses >= MIN_TRAIN and own_new["pauses"] >= MIN_TEST and unheard >= MIN_UNHEARD,
        "better_on_unheard_callers": interval[0] > 0,
        "no_more_cut_offs": own_new["cut_off_rate"] <= own_old["cut_off_rate"],
        "public_clips_kept": bool(public) and all(
            p["new"]["balanced_accuracy"] >= p["old"]["balanced_accuracy"] - MAX_PUBLIC_LOSS for p in public.values()
        ),
    }
    return {"passed": all(checks.values()), "checks": checks}


def retrain(
    rows: List[Example], caller_of: Dict[str, str], public_train: List[np.ndarray], public_test: Dict[str, List[np.ndarray]],
    out: Path, current: str = "", *, calls: str = "real", agent_id: Optional[str] = None, progress: Callable[[str], None] = lambda _: None,
) -> Dict[str, Any]:
    """Train on `rows` (with audio), benchmark the exported file against
    `current` on callers it never heard, write the model and its report.

    `calls` is "real" or "simulated"; only the former may go live.
    `public_train` is [Encoder rows, done]; `public_test` maps a language to such a pair."""
    callers = [caller_of.get(r["call_id"], r["call_id"]) for r in rows]
    if len(set(callers)) <= MIN_TEST_CALLERS:
        raise ValueError(f"Needs more than {MIN_TEST_CALLERS} callers; found {len(set(callers))}")
    test_callers = held_out(callers)
    test = np.isin(callers, test_callers)
    done = np.array([r["complete"] for r in rows])
    if len(set(done[test])) < 2 or len(set(done[~test])) < 2:
        raise ValueError("Needs both finished and unfinished pauses among training and held-out callers")

    encode = Encoder()
    progress(f"encoding {int((~test).sum())} training pauses")
    own = np.array([encode(r["audio"]) for r, held in zip(rows, test) if not held])
    head = train(own, done[~test], public_train[0], public_train[1])
    export(head, out)

    # From here on only the exported file is scored, through Pipecat's analyzer.
    progress(f"benchmarking on {int(test.sum())} pauses of unheard callers")
    new_model, old_model = TurnModel(path=str(out)), TurnModel(current)
    held = [r for r, t in zip(rows, test) if t]
    new = np.array([new_model.probability(r["audio"]) for r in held])
    old = np.array([old_model.probability(r["audio"]) for r in held])
    interval = gain_interval(old, new, done[test], [c for c, t in zip(callers, test) if t])
    own_old, own_new = score(old, done[test]), score(new, done[test])
    before, after = load_head(resolve(current)), load_head(str(out))
    public = {
        lang: {"old": score(predict(before, x), y), "new": score(predict(after, x), y)} for lang, (x, y) in public_test.items()
    }
    report = {
        "model": out.stem, "sha256": sha256(out), "compared_with": old_model.name,
        "calls": calls, "agent_id": agent_id,
        "made_at": datetime.now(timezone.utc).isoformat(),
        "training": {"calls": len({r["call_id"] for r, t in zip(rows, test) if not t}), "pauses": int((~test).sum()),
                     "callers": len(set(callers) - set(test_callers)), "public_clips": len(public_train[1]),
                     "reviewed": sum(r["source"] == "review" for r, t in zip(rows, test) if not t)},
        "unheard_callers": {"callers": len(test_callers), "calls": len({r["call_id"] for r in held}), "old": own_old, "new": own_new,
                            "gain": round(own_new["balanced_accuracy"] - own_old["balanced_accuracy"], 4), "gain_95": interval},
        "public": public,
        "gate": gate(own_old, own_new, interval, public, int((~test).sum()), len(test_callers)),
    }
    if calls == "simulated":  # a real caller's id is their phone number
        who = np.array([c for c, t in zip(callers, test) if t])
        report["per_caller"] = {
            c: {"old": score(old[who == c], done[test][who == c]), "new": score(new[who == c], done[test][who == c])}
            for c in test_callers if len(set(done[test][who == c])) == 2
        }
    out.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report
