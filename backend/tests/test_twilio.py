from urllib.parse import parse_qs
from xml.etree import ElementTree

import httpx
import pytest

from app import telephony
from app.telephony import OutboundCall, TelephonyError
from app.telephony.twilio import TwilioProvider, signature, stream_twiml, valid_signature


def test_stream_twiml_escapes_parameters():
    tricky = """a "quoted" 'mixed' <tag> & more"""
    xml = stream_twiml("wss://example.ngrok.app/ws", {"contact_id": "abc", "note": tricky})
    stream = ElementTree.fromstring(xml).find("Connect/Stream")
    assert stream.get("url") == "wss://example.ngrok.app/ws"
    assert {p.get("name"): p.get("value") for p in stream.findall("Parameter")} == {"contact_id": "abc", "note": tricky}


def test_signature_round_trip_and_tampering():
    url = "https://example.ngrok.app/api/telephony/twilio/status"
    params = {"CallSid": "CA123", "CallStatus": "no-answer", "AccountSid": "AC1"}
    sig = signature("token", url, params)
    assert valid_signature("token", url, params, sig)
    assert not valid_signature("token", url, {**params, "CallStatus": "completed"}, sig)
    assert not valid_signature("other", url, params, sig)
    assert not valid_signature("token", url + "?x=1", params, sig)
    assert not valid_signature("token", url, params, None)
    # Parameter order doesn't matter: Twilio sorts by name.
    assert signature("token", url, dict(reversed(list(params.items())))) == sig


def _provider(handler) -> TwilioProvider:
    return TwilioProvider("AC123", "secret", "wss://example.ngrok.app/ws", transport=httpx.MockTransport(handler))


async def test_place_call_sends_twiml_and_callback():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["form"] = parse_qs(request.content.decode())
        return httpx.Response(201, json={"sid": "CA999", "status": "queued"})

    call = OutboundCall(
        to="+919876543210",
        from_number="+15550001111",
        stream_parameters={"contact_id": "c1", "attempt": "2", "token": "t"},
        status_callback_url="https://example.ngrok.app/api/telephony/twilio/status",
        ring_timeout_secs=25,
    )
    assert await _provider(handler).place_call(call) == "CA999"
    assert seen["url"] == "https://api.twilio.com/2010-04-01/Accounts/AC123/Calls.json"
    assert seen["auth"].startswith("Basic ")
    form = seen["form"]
    assert form["To"] == ["+919876543210"] and form["From"] == ["+15550001111"] and form["Timeout"] == ["25"]
    assert form["StatusCallbackEvent"] == ["initiated", "ringing", "answered", "completed"]
    assert '<Parameter name="attempt" value="2"/>' in form["Twiml"][0]


@pytest.mark.parametrize(
    "status, body, retryable",
    [
        (400, {"code": 21211, "message": "Invalid 'To' Phone Number"}, False),
        (400, {"code": 21219, "message": "Unverified number"}, False),
        (401, {"code": 20003, "message": "Authenticate"}, False),
        (429, {"code": 20429, "message": "Too many requests"}, True),
        (503, {}, True),
    ],
)
async def test_place_call_errors(status, body, retryable):
    provider = _provider(lambda request: httpx.Response(status, json=body))
    with pytest.raises(TelephonyError) as e:
        await provider.place_call(OutboundCall(to="+919876543210", from_number="+1555"))
    assert e.value.retryable is retryable


async def test_place_call_network_error_is_retryable():
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(TelephonyError) as e:
        await _provider(handler).place_call(OutboundCall(to="+919876543210", from_number="+1555"))
    assert e.value.retryable


def test_configuration_from_env(monkeypatch):
    for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "PUBLIC_API_URL", "TWILIO_FROM_NUMBER"):
        monkeypatch.delenv(key, raising=False)
    assert telephony.get_provider() is None
    assert len(telephony.status()["missing"]) == 3

    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "t")
    monkeypatch.setenv("PUBLIC_API_URL", "http://localhost:7860")
    assert telephony.get_provider() is None  # Twilio can't reach plain http localhost

    monkeypatch.setenv("PUBLIC_API_URL", "https://abc.ngrok.app/")
    monkeypatch.setenv("TWILIO_FROM_NUMBER", "+15550001111")
    provider = telephony.get_provider()
    assert isinstance(provider, TwilioProvider) and provider.ws_url == "wss://abc.ngrok.app/ws"
    assert telephony.status_callback_url() == "https://abc.ngrok.app/api/telephony/twilio/status"
    assert telephony.status() == {
        "provider": "twilio", "configured": True, "missing": [], "default_from_number": "+15550001111",
    }
