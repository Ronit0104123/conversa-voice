"""
Outbound telephony, configured from the environment:

    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN   Twilio credentials
    TWILIO_FROM_NUMBER                      default caller ID for campaigns
    PUBLIC_API_URL                          https URL Twilio can reach (e.g. an ngrok URL)
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from app.telephony.base import OutboundCall, TelephonyError, TelephonyProvider
from app.telephony.twilio import TwilioProvider


def public_url() -> str:
    return (os.getenv("PUBLIC_API_URL") or "").rstrip("/")


def status_callback_url() -> str:
    return f"{public_url()}/api/telephony/twilio/status"


def media_stream_url() -> str:
    host = urlparse(public_url()).netloc
    return f"wss://{host}/ws"


def default_from_number() -> str:
    return os.getenv("TWILIO_FROM_NUMBER", "").strip()


def missing_settings() -> List[str]:
    missing = [k for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN") if not os.getenv(k, "").strip()]
    if not public_url().startswith("https://"):
        missing.append("PUBLIC_API_URL (an https URL Twilio can reach)")
    return missing


def get_provider() -> Optional[TelephonyProvider]:
    if missing_settings():
        return None
    return TwilioProvider(os.environ["TWILIO_ACCOUNT_SID"].strip(), os.environ["TWILIO_AUTH_TOKEN"].strip(), media_stream_url())


def status() -> Dict[str, Any]:
    """For the Studio: can campaigns place real calls on this server?"""
    missing = missing_settings()
    return {
        "provider": "twilio",
        "configured": not missing,
        "missing": missing,
        "default_from_number": default_from_number() or None,
    }


__all__ = [
    "OutboundCall",
    "TelephonyError",
    "TelephonyProvider",
    "default_from_number",
    "get_provider",
    "media_stream_url",
    "public_url",
    "status",
    "status_callback_url",
]
