"""
Access control for the API.

One admin token (ADMIN_TOKEN) guards everything that changes agents. With
PUBLIC_STUDIO=1, anyone may read the Studio (agents, prompts, call logs) but
not change it — handy for showing the project without sharing the token.
"""
from __future__ import annotations

import hmac
import os

from fastapi import HTTPException, Request


def require_admin(request: Request) -> None:
    """Agents, calls and transcripts are private.

    Send `Authorization: Bearer <ADMIN_TOKEN>`. If ADMIN_TOKEN isn't set, only
    requests from this machine are allowed (local development).
    """
    token = os.getenv("ADMIN_TOKEN", "")
    if not token:
        if request.client and request.client.host in ("127.0.0.1", "::1", "localhost"):
            return
        raise HTTPException(status_code=401, detail="Admin access required")
    sent = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(sent, token):
        raise HTTPException(status_code=401, detail="Admin access required")


def public_studio() -> bool:
    """PUBLIC_STUDIO=1 lets anyone browse the Studio read-only (portfolio demos)."""
    return os.getenv("PUBLIC_STUDIO", "").lower() in ("1", "true", "yes")


def is_admin(request: Request) -> bool:
    try:
        require_admin(request)
        return True
    except HTTPException:
        return False


def require_viewer(request: Request) -> None:
    """Reads: open to everyone when the Studio is public, else admin only."""
    if not public_studio():
        require_admin(request)


