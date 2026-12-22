import json
from unittest.mock import AsyncMock
from xml.etree import ElementTree

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pipecat.runner.types import WebSocketRunnerArguments
from twilio.request_validator import RequestValidator

from app import bot
from app.agents.repo import AgentRepo
from app.api import inbound
from app.core.store import init_db

pytestmark = pytest.mark.db
FORM = {"AccountSid": "AC123", "CallSid": "CA123", "To": "+14155550182", "From": "+14155550183"}


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "secret")
    monkeypatch.setenv("TWILIO_PUBLIC_HOST", "voice.example.org")
    await init_db()
    app = FastAPI()
    app.include_router(inbound.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://internal") as client:
        yield client


async def dial(client, **overrides):
    form = {**FORM, **overrides}
    signature = RequestValidator("secret").compute_signature("https://voice.example.org" + inbound.PATH, form)
    response = await client.post(inbound.PATH, data=form, headers={"X-Twilio-Signature": signature})
    assert response.status_code == 200
    return ElementTree.fromstring(response.text)


def stream_socket(params, call_id=FORM["CallSid"]):
    async def messages():
        yield json.dumps({"event": "connected"})
        yield json.dumps({"event": "start", "start": {
            "streamSid": "MZ123", "callSid": call_id, "customParameters": params,
        }})

    ws = AsyncMock()
    ws.iter_text = messages
    return ws


async def test_inbound(client, monkeypatch):
    assert (await client.post(inbound.PATH, data=FORM)).status_code == 403
    agent = await AgentRepo.create("Support", phone_numbers=["+1 415 555 0182"])
    assert (await dial(client, To="+4414155550182")).find("Reject") is not None
    stream = (await dial(client)).find("Connect/Stream")
    assert stream.get("url") == "wss://voice.example.org/ws"
    params = {p.get("name"): p.get("value") for p in stream}
    assert params["to_number"] == FORM["To"]
    assert params["from_number"] == FORM["From"]

    ws = stream_socket(params)
    run = AsyncMock()
    monkeypatch.setattr(bot, "run_bot", run)
    await bot.bot(WebSocketRunnerArguments(websocket=ws))
    assert run.await_args.args[3].id == agent.id
    assert run.await_args.args[1].caller_number == FORM["From"]
    await bot.bot(WebSocketRunnerArguments(websocket=ws))
    ws.close.assert_awaited_once_with(code=1008)
    run.assert_awaited_once()
    await AgentRepo.update(agent.id, archived=True)
    assert (await dial(client)).find("Reject") is not None


async def test_setup(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "admin")
    assert (await client.get("/api/twilio/setup")).status_code == 401
    response = await client.get("/api/twilio/setup", headers={"Authorization": "Bearer admin"})
    assert response.json()["webhook"] == "https://voice.example.org/api/twilio/voice"
    assert "secret" not in response.text


async def test_check_owned_number(client, monkeypatch):
    from httpx import Request, Response

    agent = await AgentRepo.create("Check", phone_numbers=["+1 415 555 0186"])
    row = {"phone_number": "+14155550186", "capabilities": {"voice": True},
           "voice_url": "https://voice.example.org/api/twilio/voice", "voice_method": "POST"}

    async def lookup(self, url, params):
        assert params == {"PhoneNumber": "+14155550186"}
        return Response(200, json={"incoming_phone_numbers": [row]}, request=Request("GET", url))

    monkeypatch.setattr(AsyncClient, "get", lookup)
    path = "/api/twilio/check?agent_id=" + agent.id
    assert (await client.post(path)).json() == {"+1 415 555 0186": "Webhook matches"}
    row["voice_method"] = "GET"
    assert "Check" in (await client.post(path)).json()["+1 415 555 0186"]


@pytest.mark.parametrize("suffix, change", enumerate(["reassign", "country", "archive", "caller", "sid", "missing_ticket"]))
async def test_stream_binding(client, monkeypatch, suffix, change):
    number = f"+1415555019{suffix}"
    agent = await AgentRepo.create("Original", phone_numbers=[number])
    xml = await dial(client, To=number)
    params = {p.get("name"): p.get("value") for p in xml.findall(".//Parameter")}
    if change == "reassign":
        await AgentRepo.update(agent.id, phone_numbers=[])
        await AgentRepo.create("Replacement", phone_numbers=[number])
    elif change == "country":
        await AgentRepo.update(agent.id, phone_numbers=["+44" + number[2:]])
    elif change == "archive":
        await AgentRepo.update(agent.id, archived=True)
    elif change == "caller":
        params["from_number"] = "+14155550189"
    elif change == "missing_ticket":
        del params["ticket"]

    ws = stream_socket(params, "CA456" if change == "sid" else FORM["CallSid"])
    run = AsyncMock()
    monkeypatch.setattr(bot, "run_bot", run)
    await bot.bot(WebSocketRunnerArguments(websocket=ws))
    run.assert_not_awaited()
    ws.close.assert_awaited_once_with(code=1008)


async def test_missing_settings_and_wrong_account(client, monkeypatch):
    other = dict(FORM, AccountSid="AC-other")
    signature = RequestValidator("secret").compute_signature("https://voice.example.org" + inbound.PATH, other)
    r = await client.post(inbound.PATH, data=other, headers={"X-Twilio-Signature": signature})
    assert r.status_code == 403
    monkeypatch.delenv("TWILIO_AUTH_TOKEN")
    assert (await client.post(inbound.PATH, data=FORM)).status_code == 503
    assert (await client.post("/api/twilio/check?agent_id=demo")).status_code == 503
