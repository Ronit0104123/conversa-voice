"""Where recordings live on disk: one stereo FLAC per call, named by call id,
in the `recording.dir` of app.yaml (relative paths are under backend/)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from app.config import BACKEND_DIR, get_app_config

_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,128}$")


def recordings_dir() -> Path:
    raw = Path(str(get_app_config().recording.get("dir") or "data/recordings"))
    return raw if raw.is_absolute() else BACKEND_DIR / raw


def recording_path(call_id: str) -> Optional[Path]:
    """The file for a call, or None for an id that isn't a safe file name."""
    if not isinstance(call_id, str) or not _SAFE_ID.match(call_id):
        return None
    return recordings_dir() / f"{call_id}.flac"


def retention_days() -> int:
    return int(get_app_config().recording.get("retention_days") or 30)
