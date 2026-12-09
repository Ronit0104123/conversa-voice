"""
Smart Turn models an agent can use: Pipecat's bundled v3.2, or a fine-tuned
ONNX file dropped into `smart_turn.models_dir` (app.yaml; relative paths are
under backend/). A model's name is its file name without `.onnx`.

An agent names its model in `turn_taking.smart_turn_model` ("" = bundled).
A name whose file has gone falls back to the bundled model with a warning,
so a deleted file never breaks calls.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import structlog

from app.config import BACKEND_DIR, get_app_config

logger = structlog.get_logger(__name__)

BUNDLED = "smart-turn-v3.2"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")


def models_dir() -> Path:
    raw = Path(str((get_app_config().smart_turn or {}).get("models_dir") or "data/models/smart-turn"))
    return raw if raw.is_absolute() else BACKEND_DIR / raw


def available() -> List[Dict[str, Any]]:
    """The bundled model first, then every valid .onnx in the models dir."""
    out: List[Dict[str, Any]] = [{"name": "", "label": f"{BUNDLED} (bundled)", "bundled": True}]
    folder = models_dir()
    if folder.is_dir():
        for path in sorted(folder.glob("*.onnx")):
            if not NAME.match(path.stem):
                continue
            stat = path.stat()
            out.append(
                {
                    "name": path.stem,
                    "label": path.stem,
                    "bundled": False,
                    "size_mb": round(stat.st_size / 1e6, 1),
                    "added_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                }
            )
    return out


def resolve(name: str) -> Optional[str]:
    """The ONNX path for an agent's model name; None means the bundled one."""
    if not name:
        return None
    path = models_dir() / f"{name}.onnx"
    if NAME.match(name) and path.is_file():
        return str(path)
    logger.warning("smart_turn_model_missing", model=name, dir=str(models_dir()))
    return None
