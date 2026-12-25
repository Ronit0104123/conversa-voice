"""Twilio Voice webhook and single-use handoff to the Pipecat media stream."""
import asyncio
import os
import re
import secrets

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import VoiceResponse

from app.agents.repo import AgentRecord, AgentRepo
from app.api.auth import require_admin
from app.config import stack_summary
from app.core.store import init_db

router = APIRouter()
PATH = "/api/twilio/voice"
# The webhook and /ws run on the same event loop in app.server.
_pending: dict[str, tuple[str, str, str, str]] = {}


def _settings():
    host = os.getenv("TWILIO_PUBLIC_HOST", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        host = ""
    return host, os.getenv("TWILIO_ACCOUNT_SID", "").strip(), os.getenv("TWILIO_AUTH_TOKEN", "").strip()


def _digits(number: str) -> str:
    return re.sub(r"[^0-9]", "", number)


async def inbound_agent(number: str) -> AgentRecord | None:
    """Check the full dialed number at both webhook and stream connection."""
    agent = await AgentRepo.by_phone_number(number)
    if agent and any(_digits(n) == _digits(number) for n in agent.phone_numbers):
        return agent
    return None


@router.get("/api/twilio/setup", dependencies=[Depends(require_admin)])
async def setup():
    host, sid, token = _settings()
    return {
        "webhook": f"https://{host}{PATH}" if host else None,
        "credentials": bool(sid and token),
        "live": stack_summary()["live"],
    }


@router.post("/api/twilio/check", dependencies=[Depends(require_admin)])
async def check(agent_id: str):
    host, sid, token = _settings()
    if not (host and sid and token):
        raise HTTPException(503, "Configure the Twilio host and credentials first.")
    await init_db()
    agent = await AgentRepo.get(agent_id)
    if not agent or agent.archived:
        raise HTTPException(404, "Active agent not found.")
    results = {}
    async with httpx.AsyncClient(auth=(sid, token), timeout=8) as client:
        for number in agent.phone_numbers:
            try:
                response = await client.get(
                    f"https://api.twilio.com/2010-04-01/Accounts/{sid}/IncomingPhoneNumbers.json",
                    params={"PhoneNumber": "+" + _digits(number)},
                )
                response.raise_for_status()
                rows = response.json()["incoming_phone_numbers"]
            except (httpx.HTTPError, ValueError, KeyError):
                raise HTTPException(502, "Could not read Twilio numbers. Check account access and retry.")
            row = next((r for r in rows if r["phone_number"] == "+" + _digits(number)), None)
            if not row or not row.get("capabilities", {}).get("voice"):
                results[number] = "No matching voice number in this account"
            elif (row.get("voice_url") != f"https://{host}{PATH}" or row.get("voice_method") != "POST"
                  or row.get("voice_application_sid") or row.get("trunk_sid")):
                results[number] = "Check the number’s Voice webhook and POST method"
            else:
                results[number] = "Webhook matches"
    return results


@router.post(PATH)
async def voice(request: Request):
    host, sid, token = _settings()
    if not (host and sid and token):
        raise HTTPException(503, "Phone service unavailable")
    form = await request.form()
    signature = request.headers.get("x-twilio-signature", "")
    if form.get("AccountSid") != sid or not RequestValidator(token).validate(
        f"https://{host}{PATH}", form, signature
    ):
        raise HTTPException(403, "Invalid Twilio request")
    to, caller, call_id = (str(form.get(k, "")) for k in ("To", "From", "CallSid"))
    await init_db()
    agent = await inbound_agent(to)
    xml = VoiceResponse()
    if not call_id or not agent:
        xml.reject()
    else:
        ticket = secrets.token_urlsafe(32)
        _pending[ticket] = (call_id, to, caller, agent.id)
        asyncio.get_running_loop().call_later(60, _pending.pop, ticket, None)
        stream = xml.connect().stream(url=f"wss://{host}/ws")
        for name, value in (("to_number", to), ("from_number", caller), ("ticket", ticket)):
            stream.parameter(name=name, value=value)
    return Response(str(xml), media_type="application/xml")


def claim_stream(call_data) -> str | None:
    """Bind a single stream to the signed call and its original agent."""
    ticket = call_data.body.get("ticket")
    pending = _pending.pop(ticket, None) if isinstance(ticket, str) else None
    if pending and pending[:3] == (call_data.call_id, call_data.to_number, call_data.from_number):
        return pending[3]
    return None
