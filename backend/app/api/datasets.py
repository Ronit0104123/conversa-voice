"""
Dataset downloads for the Studio: Smart Turn training examples and ASR test
cases from reviewed calls, as zipped Hugging Face audiofolders. Built in
memory, so meant for up to a few thousand examples; for more, run
`python -m scripts.export_dataset`.
"""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from app.api.auth import require_admin
from app.core.store import CallRepo, init_db
from app.quality.dataset import endpoint_examples, summary, transcript_examples, write_asr, write_smart_turn

router = APIRouter(prefix="/api/datasets", tags=["datasets"])

MAX_CALLS = 2000


async def _db_ready() -> None:
    await init_db()


_admin = [Depends(require_admin), Depends(_db_ready)]


@router.get("", dependencies=_admin)
async def dataset_summary(agent_id: Optional[str] = None):
    """How many examples each export would hold."""
    return summary(await CallRepo.recorded_rows(agent_id, limit=MAX_CALLS, labelled_only=True))


def _zip(kind: str, calls, include_auto: bool) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as z:  # FLAC is already compressed
        def add(name: str, data: bytes) -> None:
            z.writestr(name, data)

        if kind == "smart-turn":
            write_smart_turn((ex for c in calls for ex in endpoint_examples(c, include_auto)), add)
        else:
            write_asr((ex for c in calls for ex in transcript_examples(c)), add)
    return buffer.getvalue()


@router.get("/{kind}.zip", dependencies=_admin)
async def download_dataset(
    kind: Literal["smart-turn", "asr"],
    agent_id: Optional[str] = None,
    include_auto: bool = Query(False, description="Smart Turn only: add decisions the calls confirmed"),
):
    labelled_only = not (kind == "smart-turn" and include_auto)
    calls = await CallRepo.recorded_rows(agent_id, limit=MAX_CALLS, labelled_only=labelled_only)
    data = await run_in_threadpool(_zip, kind, calls, include_auto)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    name = f"conversa-{kind}-{agent_id or 'all'}-{stamp}.zip"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})
