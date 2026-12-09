"""
Delete old recordings.

A recording is kept for `recording.retention_days` (app.yaml). Calls with a
flagged or labelled turn are kept for good: they are the examples the
platform learns from. Runs at server start and then every few hours.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Iterable, List, Set

import structlog

from app.core.store import CallRepo, init_db
from app.recording.store import recordings_dir, retention_days

logger = structlog.get_logger(__name__)

PRUNE_EVERY_SECS = 6 * 3600


def expired(files: Iterable[Path], max_age_days: int, now: float) -> List[Path]:
    cutoff = now - max_age_days * 86400
    return [f for f in files if f.stat().st_mtime < cutoff]


async def prune(now: float | None = None) -> int:
    """Delete expired recordings of calls nobody flagged or labelled; returns
    how many files were deleted."""
    folder = recordings_dir()
    if not folder.is_dir():
        return 0
    old = expired(folder.glob("*.flac"), retention_days(), now or time.time())
    if not old:
        return 0
    await init_db()
    keep: Set[str] = await CallRepo.ids_worth_keeping([f.stem for f in old])
    removed = 0
    for f in old:
        if f.stem not in keep:
            f.unlink(missing_ok=True)
            removed += 1
    if removed:
        logger.info("recordings.pruned", removed=removed, kept=len(old) - removed)
    return removed


async def prune_forever() -> None:
    while True:
        try:
            await prune()
        except Exception:
            logger.exception("recordings.prune_failed")
        await asyncio.sleep(PRUNE_EVERY_SECS)
