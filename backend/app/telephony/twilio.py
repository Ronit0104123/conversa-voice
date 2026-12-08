"""
Twilio outbound calls.

We create the call with inline TwiML that connects it to our media-stream
WebSocket (the same /ws endpoint inbound calls use), passing the contact id
and a signed token as stream parameters. The bot reads them when the stream
starts. Ringing, no-answer and busy come back on the status callback.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Dict, Mapping, Optional
from xml.sax.saxutils import quoteattr

import httpx
import structlog

from app.telephony.base import OutboundCall, TelephonyError

logger = structlog.get_logger(__name__)

API_BASE = "https://api.twilio.com/2010-04-01"
# Twilio error codes that another attempt won't fix.
# 13223/13224: invalid "To" number, 21210/21212: bad caller ID,
# 21215/21219: number not allowed (geo permissions / trial account).
PERMANENT_ERRORS = {13223, 13224, 21210, 21211, 21212, 21215, 21219, 21217}


def stream_twiml(ws_url: str, parameters: Mapping[str, str]) -> str:
    params = "".join(
        f"<Parameter name={quoteattr(str(k))} value={quoteattr(str(v))}/>" for k, v in parameters.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Connect><Stream url={quoteattr(ws_url)}>{params}</Stream></Connect></Response>"
    )


def signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
    """Twilio's X-Twilio-Signature for a form POST to `url`."""
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def valid_signature(auth_token: str, url: str, params: Mapping[str, str], given: Optional[str]) -> bool:
    return bool(given) and hmac.compare_digest(signature(auth_token, url, params), given)


class TwilioProvider:
    name = "twilio"

    def __init__(
        self,
        account_sid: str,
        auth_token: str,
        ws_url: str,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.ws_url = ws_url
        self._transport = transport

    async def place_call(self, call: OutboundCall) -> str:
        form: Dict[str, str | list[str]] = {
            "To": call.to,
            "From": call.from_number,
            "Twiml": stream_twiml(self.ws_url, call.stream_parameters),
            "Timeout": str(call.ring_timeout_secs),
        }
        if call.status_callback_url:
            form["StatusCallback"] = call.status_callback_url
            form["StatusCallbackMethod"] = "POST"
            form["StatusCallbackEvent"] = ["initiated", "ringing", "answered", "completed"]

        url = f"{API_BASE}/Accounts/{self.account_sid}/Calls.json"
        try:
            async with httpx.AsyncClient(timeout=15, transport=self._transport) as client:
                response = await client.post(url, data=form, auth=(self.account_sid, self.auth_token))
        except httpx.HTTPError as e:
            raise TelephonyError(f"Twilio unreachable: {type(e).__name__}") from e

        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400:
            code = body.get("code")
            message = body.get("message") or f"HTTP {response.status_code}"
            logger.warning("twilio.call_rejected", status=response.status_code, code=code)
            retryable = code not in PERMANENT_ERRORS and response.status_code not in (400, 401, 403, 404)
            raise TelephonyError(f"Twilio error {code or response.status_code}: {message}", retryable=retryable)
        sid = body.get("sid")
        if not sid:
            raise TelephonyError("Twilio returned no call sid")
        return sid
