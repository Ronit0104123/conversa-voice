"""Carrier callbacks. Twilio posts call status changes here for every
campaign call; requests are checked against Twilio's signature."""
from __future__ import annotations

import os

import structlog
from fastapi import APIRouter, HTTPException, Request

from app import telephony
from app.campaigns import service
from app.core.store import init_db
from app.telephony.twilio import valid_signature

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/api/telephony", tags=["telephony"])


@router.post("/twilio/status")
async def twilio_status(request: Request):
    form = {k: str(v) for k, v in (await request.form()).items()}
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    if not auth_token:
        raise HTTPException(status_code=503, detail="Twilio isn't configured")
    # Twilio signs the public URL it called, not the one we see behind a proxy.
    if not valid_signature(auth_token, telephony.status_callback_url(), form, request.headers.get("x-twilio-signature")):
        raise HTTPException(status_code=403, detail="Invalid signature")

    call_sid, status = form.get("CallSid", ""), form.get("CallStatus", "")
    logger.info("twilio.status", call_sid=call_sid, status=status)
    if call_sid and status:
        await init_db()
        await service.provider_status(call_sid, status)
    return {"ok": True}
