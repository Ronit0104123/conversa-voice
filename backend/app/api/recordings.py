"""
Call audio for the Studio: the whole recording, or one clip cut from it.

Recordings are a caller's voice, so both need the admin token even when the
Studio is public.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response

from app.api.auth import require_admin
from app.recording.clips import encode, read_clip
from app.recording.store import recording_path

router = APIRouter(prefix="/api/calls", tags=["recordings"], dependencies=[Depends(require_admin)])

MAX_CLIP_SECS = 60.0


def _file_or_404(call_id: str):
    path = recording_path(call_id)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="No recording for this call")
    return path


@router.get("/{call_id}/recording")
async def recording(call_id: str):
    """The call as a stereo FLAC: caller left, agent right."""
    return FileResponse(_file_or_404(call_id), media_type="audio/flac", filename=f"{call_id}.flac")


@router.get("/{call_id}/clip")
async def clip(
    call_id: str,
    start: float = Query(..., ge=0),
    end: float = Query(..., gt=0),
    channel: Literal["caller", "agent", "both"] = "caller",
):
    """A WAV clip (16 kHz mono) between two points of the call, in seconds."""
    if end <= start or end - start > MAX_CLIP_SECS:
        raise HTTPException(status_code=422, detail=f"A clip is 0 to {MAX_CLIP_SECS:.0f} seconds long")
    path = _file_or_404(call_id)
    samples = await run_in_threadpool(read_clip, path, start, end, channel)
    return Response(encode(samples, 16000), media_type="audio/wav")
