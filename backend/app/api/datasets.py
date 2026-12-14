"""
The Studio's ASR test set download: test cases from reviewed calls, as a
zipped Hugging Face audiofolder. Built in memory, so meant for up to a few
thousand examples; for more, run `python -m scripts.export_dataset`.
"""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from app.api.auth import require_admin
from app.core.store import CallRepo, init_db
from app.quality.dataset import summary, transcript_examples, write_asr

router = APIRouter(prefix="/api/datasets", tags=["datasets"])

MAX_CALLS = 2000


async def _db_ready() -> None:
    await init_db()


_admin = [Depends(require_admin), Depends(_db_ready)]


@router.get("", dependencies=_admin)
async def dataset_summary(agent_id: Optional[str] = None):
    """How many examples each export would hold."""
    return summary(await CallRepo.recorded_rows(agent_id, limit=MAX_CALLS, labelled_only=True))


def _zip(calls) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as z:  # FLAC is already compressed
        write_asr((ex for c in calls for ex in transcript_examples(c)), z.writestr)
    return buffer.getvalue()


@router.get("/{kind}.zip", dependencies=_admin)
async def download_dataset(kind: Literal["asr"], agent_id: Optional[str] = None):
    calls = await CallRepo.recorded_rows(agent_id, limit=MAX_CALLS, labelled_only=True)
    data = await run_in_threadpool(_zip, calls)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    name = f"conversa-{kind}-{agent_id or 'all'}-{stamp}.zip"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})
