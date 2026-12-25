"""
Retrained Smart Turn models, and the rule that only a better one goes live.

app/quality/turn_training.py writes `<name>.onnx` and `<name>.json` (the
benchmark against the model it would replace) into `smart_turn.models_dir`.
An agent names its model in `turn_taking.smart_turn_model` ("" = Pipecat's
bundled v3.2). A model runs on calls only if its report says it passed the
gate, on real calls, and the report was made for exactly this file (SHA-256).
Anything else falls back to the bundled model with a warning, so neither a
deleted file nor an unproven one ever reaches a caller. Saving an agent with a
model also requires that it beat the one that agent runs, on its own calls.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import structlog

from app.config import BACKEND_DIR, get_app_config

logger = structlog.get_logger(__name__)

BUNDLED = "smart-turn-v3.2"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")
_HASHES: Dict[tuple, str] = {}


def models_dir() -> Path:
    raw = Path(str((get_app_config().smart_turn or {}).get("models_dir") or "data/models/smart-turn"))
    return raw if raw.is_absolute() else BACKEND_DIR / raw


def sha256(path: Path) -> str:
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key not in _HASHES:
        _HASHES[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    return _HASHES[key]


def report(name: str) -> Optional[Dict[str, Any]]:
    try:
        return json.loads((models_dir() / f"{name}.json").read_text())
    except (OSError, ValueError):
        return None


def refusal(name: str) -> Optional[str]:
    """Why this model may not run on calls, or None if it may."""
    path = models_dir() / f"{name}.onnx"
    if not NAME.match(name) or not path.is_file():
        return "no such model"
    found = report(name)
    if not isinstance(found, dict):
        return "it was never benchmarked"
    if (found.get("gate") or {}).get("passed") is not True:
        return "it did not beat the current model"
    if found.get("sha256") != sha256(path):
        return "the file is not the one that was benchmarked"
    # Scripted test callers can show that retraining works, not that this
    # model is better for real ones.
    if found.get("calls") != "real":
        return "it was only benchmarked on simulated calls"
    return None


def switch_refusal(new: str, current: str, agent_id: Optional[str]) -> Optional[str]:
    """Why an agent running `current` may not be saved with `new`, or None.
    Going back to the bundled model, or changing nothing, is always fine."""
    if not new or new == current:
        return None
    why = refusal(new)
    if why:
        return why
    found = report(new) or {}
    if found.get("agent_id") != agent_id:
        return "it was benchmarked on another agent's calls"
    running = current if current and refusal(current) is None else BUNDLED
    if found.get("compared_with") != running:
        return f"it was compared with {found.get('compared_with')}, not with {running}, which this agent runs"
    return None


def resolve(name: str) -> Optional[str]:
    """The ONNX path for an agent's model; None means the bundled one."""
    if not name:
        return None
    why = refusal(name)
    if why is None:
        return str(models_dir() / f"{name}.onnx")
    logger.warning("smart_turn_model_refused", model=name, reason=why)
    return None


def available() -> List[Dict[str, Any]]:
    """The bundled model, then every retrained one with its benchmark."""
    out: List[Dict[str, Any]] = [{"name": "", "label": f"{BUNDLED} (bundled)", "live_ok": True}]
    folder = models_dir()
    for path in sorted(folder.glob("*.onnx")) if folder.is_dir() else []:
        if NAME.match(path.stem):
            why = refusal(path.stem)
            out.append({"name": path.stem, "label": path.stem, "live_ok": why is None, "reason": why})
    return out
