import csv
import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app import llm
from app.agent.post_call import after_call
from app.agent.state import CallState
from app.agents.repo import AgentRepo
from app.agents.templates import get_template
from app.api.main import app
from app.bot import resolve_outbound
from app.campaigns import service
from app.campaigns.dialer import Dialer
from app.campaigns.models import CampaignSettings, RetryPolicy
from app.campaigns.repo import CampaignRepo, ContactRepo
from app.core.store import CallRepo, db, init_db
from app.telephony import OutboundCall, TelephonyError
from app.telephony.twilio import signature

pytestmark = pytest.mark.db

IST = timezone(timedelta(hours=5, minutes=30))
MONDAY_11AM = datetime(2027, 1, 4, 11, 0, tzinfo=IST)
PUBLIC = "https://conversa-test.ngrok.app"

CSV = (
    "Customer Name,Phone,Order ID,Amount\n"
    "Rahul,9876543210,ZV1,1299\n"
    "Priya,9876543211,ZV2,499\n"
    "Amit,9876543212,ZV3,799\n"
    "Bad,123,ZV4,1\n"
).encode()


class FakeTwilio:
    name = "fake"

    def __init__(self, fail: TelephonyError | None = None) -> None:
        self.calls: list[OutboundCall] = []
        self.sids: list[str] = []
        self.fail = fail

    async def place_call(self, call: OutboundCall) -> str:
        if self.fail:
            raise self.fail
        self.calls.append(call)
        self.sids.append(f"CA{uuid.uuid4().hex}")
        return self.sids[-1]


@pytest.fixture(autouse=True)
async def setup(monkeypatch):
    await init_db()
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "twilio-secret")
    monkeypatch.setenv("TWILIO_FROM_NUMBER", "+15550001111")
    monkeypatch.setenv("PUBLIC_API_URL", PUBLIC)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("PUBLIC_STUDIO", raising=False)
    yield
    # Keep other tests' dialer ticks from seeing this test's campaigns.
    await db().campaigns.update_many({"status": "running"}, {"$set": {"status": "cancelled"}})


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def make_agent() -> str:
    agent = await AgentRepo.create("COD test", config=get_template("cod_confirmation")["config"])
    return agent.id


async def make_campaign(settings: CampaignSettings | None = None, content: bytes = CSV) -> str:
    campaign = await service.create("Orders", await make_agent(), settings or CampaignSettings())
    await service.import_contacts(campaign.id, "orders.csv", content)
    return campaign.id


async def contacts(campaign_id: str):
    return {c.variables.get("customer_name"): c for c in await ContactRepo.all(campaign_id)}


async def started(campaign_id: str) -> None:
    await service.start(campaign_id)


async def test_api_lifecycle(client):
    agent_id = await make_agent()
    r = await client.post("/api/campaigns", json={"name": "December COD", "agent_id": agent_id})
    assert r.status_code == 201, r.text
    campaign = r.json()
    cid = campaign["id"]
    assert campaign["status"] == "draft" and campaign["agent_name"] == "COD test"
    assert campaign["settings"]["window"]["start"] == "10:00:00"

    r = await client.post(f"/api/campaigns/{cid}/start")
    assert r.status_code == 422 and "Upload contacts" in r.json()["detail"]

    r = await client.post(f"/api/campaigns/{cid}/contacts", files={"file": ("orders.csv", CSV, "text/csv")})
    assert r.status_code == 200, r.text
    upload = r.json()
    assert upload["added"] == 3 and upload["rejected"] == 1
    assert upload["errors"] == [{"row": 5, "reason": "invalid phone number", "value": "123"}]
    assert upload["variables"] == ["customer_name", "order_id", "amount"]

    # Re-uploading the same sheet adds nobody.
    again = (await client.post(f"/api/campaigns/{cid}/contacts", files={"file": ("orders.csv", CSV, "text/csv")})).json()
    assert again["added"] == 0 and again["rejected"] == 4

    listed = (await client.get(f"/api/campaigns/{cid}/contacts")).json()
    assert listed["total"] == 3
    assert listed["contacts"][0]["phone"] == "+919876543210"
    assert listed["contacts"][0]["variables"] == {"customer_name": "Rahul", "order_id": "ZV1", "amount": "1299"}

    detail = (await client.get(f"/api/campaigns/{cid}")).json()
    assert detail["stats"] == {"total": 3, "statuses": {"queued": 3}, "outcomes": {}}

    assert (await client.post(f"/api/campaigns/{cid}/start")).json()["status"] == "running"
    r = await client.put(f"/api/campaigns/{cid}", json={"name": "Renamed"})
    assert r.status_code == 409 and "Pause it first" in r.json()["detail"]
    r = await client.post(f"/api/campaigns/{cid}/contacts", files={"file": ("more.csv", b"phone\n9123456789\n", "text/csv")})
    assert r.status_code == 409
    r = await client.delete(f"/api/campaigns/{cid}")
    assert r.status_code == 409

    assert (await client.post(f"/api/campaigns/{cid}/pause")).json()["status"] == "paused"
    assert (await client.post(f"/api/campaigns/{cid}/pause")).status_code == 409
    r = await client.put(
        f"/api/campaigns/{cid}",
        json={"name": "Renamed", "settings": {"max_concurrent_calls": 5, "window": {"start": "09:30", "end": "20:00"}}},
    )
    assert r.status_code == 200 and r.json()["settings"]["max_concurrent_calls"] == 5

    cancelled = (await client.post(f"/api/campaigns/{cid}/cancel")).json()
    assert cancelled["status"] == "cancelled" and cancelled["stats"]["statuses"] == {"cancelled": 3}
    assert (await client.post(f"/api/campaigns/{cid}/start")).status_code == 409
    assert (await client.delete(f"/api/campaigns/{cid}")).json() == {"ok": True}
    assert (await client.get(f"/api/campaigns/{cid}")).status_code == 404


async def test_api_validation(client, monkeypatch):
    r = await client.post("/api/campaigns", json={"name": "X", "agent_id": "missing"})
    assert r.status_code == 422
    agent_id = await make_agent()
    r = await client.post(
        "/api/campaigns", json={"name": "X", "agent_id": agent_id, "settings": {"window": {"start": "20:00", "end": "09:00"}}}
    )
    assert r.status_code == 422
    cid = (await client.post("/api/campaigns", json={"name": "X", "agent_id": agent_id})).json()["id"]
    r = await client.post(f"/api/campaigns/{cid}/contacts", files={"file": ("x.pdf", b"%PDF", "application/pdf")})
    assert r.status_code == 422 and "csv" in r.json()["detail"]
    r = await client.post(f"/api/campaigns/{cid}/contacts", files={"file": ("x.csv", b"name\nA\n", "text/csv")})
    assert r.status_code == 422 and "phone column" in r.json()["detail"]

    await client.post(f"/api/campaigns/{cid}/contacts", files={"file": ("x.csv", b"phone\n9876543210\n", "text/csv")})
    monkeypatch.delenv("TWILIO_AUTH_TOKEN")
    r = await client.post(f"/api/campaigns/{cid}/start")
    assert r.status_code == 422 and "TWILIO_AUTH_TOKEN" in r.json()["detail"]
    status = (await client.get("/api/campaigns/telephony")).json()
    assert status["configured"] is False and status["missing"] == ["TWILIO_AUTH_TOKEN"]


async def test_dialer_respects_window_concurrency_and_rate():
    cid = await make_campaign(CampaignSettings(max_concurrent_calls=2, calls_per_minute=10))
    await started(cid)
    twilio = FakeTwilio()
    clock = {"now": MONDAY_11AM.replace(hour=9)}
    dialer = Dialer(lambda: twilio, clock=lambda: clock["now"])

    await dialer.tick()  # 9 AM: before the window opens
    assert twilio.calls == []

    clock["now"] = MONDAY_11AM
    await dialer.tick()
    assert [c.to for c in twilio.calls] == ["+919876543210", "+919876543211"]  # sheet order, two at a time
    call = twilio.calls[0]
    assert call.from_number == "+15550001111"
    assert call.status_callback_url == f"{PUBLIC}/api/telephony/twilio/status"
    assert call.stream_parameters["attempt"] == "1"
    assert service.verify_dial_token(call.stream_parameters["contact_id"], 1, call.stream_parameters["token"])

    people = await contacts(cid)
    assert people["Rahul"].status == "dialing" and people["Rahul"].provider_call_id == twilio.sids[0]
    assert people["Amit"].status == "queued"

    clock["now"] += timedelta(seconds=20)
    await dialer.tick()  # both slots busy
    assert len(twilio.calls) == 2

    await service.provider_status(twilio.sids[0], "busy")  # frees a slot
    clock["now"] += timedelta(seconds=20)
    await dialer.tick()
    assert [c.to for c in twilio.calls][-1] == "+919876543212"
    assert len(twilio.calls) == 3


async def test_calls_per_minute_limit():
    cid = await make_campaign(CampaignSettings(max_concurrent_calls=10, calls_per_minute=2))
    await started(cid)
    twilio = FakeTwilio()
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    assert len(twilio.calls) == 2
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM + timedelta(seconds=61)).tick()
    assert len(twilio.calls) == 3


async def test_no_answer_retries_then_fails():
    cid = await make_campaign(CampaignSettings(retry=RetryPolicy(max_attempts=2, retry_after_minutes=30)), b"phone\n9876543210\n")
    await started(cid)
    twilio = FakeTwilio()
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    await service.provider_status(twilio.sids[0], "no-answer")
    contact = (await ContactRepo.all(cid))[0]
    assert contact.status == "queued" and contact.attempts == 1 and contact.last_result == "no_answer"
    assert contact.next_attempt_at > datetime.now(timezone.utc)

    # A late duplicate callback about the same attempt changes nothing.
    await service.provider_status(twilio.sids[0], "failed")
    assert (await ContactRepo.get(contact.id)).last_result == "no_answer"

    await Dialer(lambda: twilio, clock=lambda: contact.next_attempt_at + timedelta(minutes=1)).tick()
    assert (await ContactRepo.get(contact.id)).attempts == 2
    await service.provider_status(twilio.sids[1], "no-answer")
    final = await ContactRepo.get(contact.id)
    assert final.status == "failed" and final.next_attempt_at is None
    assert (await CampaignRepo.get(cid)).status == "completed"  # nobody left to call


async def test_permanent_telephony_errors_fail_at_once():
    cid = await make_campaign(content=b"phone\n9876543210\n")
    await started(cid)
    twilio = FakeTwilio(fail=TelephonyError("Twilio error 21211: Invalid 'To'", retryable=False))
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    contact = (await ContactRepo.all(cid))[0]
    assert contact.status == "failed" and "21211" in contact.last_error


async def test_connected_call_flow_and_idempotency():
    cid = await make_campaign(content=b"name,phone,order_id\nRahul,9876543210,ZV1\nPriya,9876543211,ZV2\n")
    await started(cid)
    twilio = FakeTwilio()
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    params = twilio.calls[0].stream_parameters

    # The bot only accepts a valid token for the live attempt.
    assert await service.contact_for_call(params["contact_id"], params["attempt"], "forged") is None
    assert await service.contact_for_call(params["contact_id"], "2", params["token"]) is None
    assert await service.contact_for_call(params["contact_id"], "x", params["token"]) is None
    outbound = await resolve_outbound(params)
    assert outbound is not None and outbound.campaign_id == cid
    assert outbound.variables == {"name": "Rahul", "order_id": "ZV1"}
    assert outbound.agent.name == "COD test"
    assert await resolve_outbound({**params, "token": "nope"}) is None

    await service.call_started(outbound.contact, "CA0001", 240)
    contact = await ContactRepo.get(params["contact_id"])
    assert contact.status == "in_call" and contact.call_ids == ["CA0001"]

    analysis = {"outcome": "confirmed", "fields": {"disposition": "confirmed"}, "summary": "Confirmed the order."}
    await service.call_finished(contact, "CA0001", outcome="tool_used", caller_turns=3, analysis=analysis)
    done = await ContactRepo.get(contact.id)
    assert done.status == "completed" and done.outcome == "confirmed" and done.summary == "Confirmed the order."
    assert done.analysis == {"disposition": "confirmed"} and done.last_result == "completed"

    # Twilio's own "completed" callback afterwards, or a repeat, changes nothing.
    await service.provider_status(twilio.sids[0], "completed")
    await service.call_finished(contact, "CA0001", outcome="error", caller_turns=0, analysis=None)
    assert (await ContactRepo.get(contact.id)).status == "completed"
    # The token can't be replayed once the attempt is over.
    assert await service.contact_for_call(params["contact_id"], params["attempt"], params["token"]) is None

    stats = (await CampaignRepo.stats([cid]))[cid]
    assert stats["statuses"] == {"completed": 1, "dialing": 1} and stats["outcomes"] == {"confirmed": 1}


async def test_voicemail_is_retried_and_lost_callbacks_recover():
    cid = await make_campaign(content=b"phone\n9876543210\n9876543211\n")
    await started(cid)
    twilio = FakeTwilio()
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    first, second = await ContactRepo.all(cid)

    await service.call_finished(first, "CA1", outcome="abandoned", caller_turns=0, analysis=None)
    assert (await ContactRepo.get(first.id)).last_result == "no_conversation"
    assert (await ContactRepo.get(first.id)).status == "queued"

    # No status callback ever arrives for the second call: its lease expires.
    recovered = await service.recover_expired(MONDAY_11AM + timedelta(minutes=10))
    assert recovered >= 1
    lost = await ContactRepo.get(second.id)
    assert lost.status == "queued" and lost.last_result == "no_answer"


async def test_answered_but_stream_never_connected():
    cid = await make_campaign(content=b"phone\n9876543210\n")
    await started(cid)
    twilio = FakeTwilio()
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    await service.provider_status(twilio.sids[0], "completed")
    assert (await ContactRepo.all(cid))[0].last_result == "failed"


async def test_twilio_status_callback_checks_the_signature(client):
    cid = await make_campaign(content=b"phone\n9876543210\n")
    await started(cid)
    twilio = FakeTwilio()
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    url = f"{PUBLIC}/api/telephony/twilio/status"
    form = {"CallSid": twilio.sids[0], "CallStatus": "busy", "AccountSid": "AC123"}

    r = await client.post("/api/telephony/twilio/status", data=form, headers={"X-Twilio-Signature": "bad"})
    assert r.status_code == 403
    assert (await ContactRepo.all(cid))[0].status == "dialing"

    good = signature("twilio-secret", url, form)
    r = await client.post("/api/telephony/twilio/status", data=form, headers={"X-Twilio-Signature": good})
    assert r.status_code == 200
    assert (await ContactRepo.all(cid))[0].last_result == "busy"


async def test_post_call_runs_analysis_and_settles_the_contact(monkeypatch):
    cid = await make_campaign(content=b"name,phone,order_id\nRahul,9876543210,ZV1\n")
    await started(cid)
    twilio = FakeTwilio()
    await Dialer(lambda: twilio, clock=lambda: MONDAY_11AM).tick()
    outbound = await resolve_outbound(twilio.calls[0].stream_parameters)

    async def analysis_model(messages, **kwargs):
        assert "order_id: ZV1" in messages[1]["content"]
        return llm.ChatResult(message={"content": '{"disposition": "cancelled", "cancel_reason": "too costly"}'}, latency_ms=3)

    monkeypatch.setattr(llm, "chat", analysis_model)
    state = CallState(
        session_id="CA-post-call",
        channel="phone",
        caller_number=outbound.contact.phone,
        agent_id=outbound.agent.id,
        campaign_id=cid,
        contact=outbound.contact,
    )
    state.variables = outbound.variables
    await CallRepo.create(state.session_id, agent_id=outbound.agent.id)
    state.record.add_line("assistant", "Namaste")
    state.record.add_line("user", "Cancel kar do")
    state.record.set_outcome("tool_used")
    await after_call(outbound.agent.config, state)

    call = await CallRepo.get("CA-post-call")
    assert call.analysis["outcome"] == "cancelled"
    contact = await ContactRepo.get(outbound.contact.id)
    assert contact.status == "completed" and contact.outcome == "cancelled"
    assert contact.analysis["cancel_reason"] == "too costly"
    assert (await CampaignRepo.get(cid)).status == "completed"


async def test_export_and_viewer_privacy(client, monkeypatch):
    cid = await make_campaign(content=b"name,phone,note\nRahul,9876543210,=HYPERLINK(\"x\")\n")
    contact = (await ContactRepo.all(cid))[0]
    await db().campaign_contacts.update_one(
        {"_id": contact.id},
        {"$set": {"status": "completed", "outcome": "confirmed", "analysis": {"disposition": "confirmed"}, "attempts": 1}},
    )
    r = await client.get(f"/api/campaigns/{cid}/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert rows[0]["phone"] == "+919876543210" and rows[0]["outcome"] == "confirmed"
    assert rows[0]["analysis_disposition"] == "confirmed"
    assert rows[0]["note"].startswith("'=")  # formula neutralised

    monkeypatch.setenv("ADMIN_TOKEN", "admin")
    monkeypatch.setenv("PUBLIC_STUDIO", "1")
    viewer = (await client.get(f"/api/campaigns/{cid}/contacts")).json()["contacts"][0]
    assert viewer["phone"] == "•••3210" and viewer["variables"] == {} and viewer["outcome"] == "confirmed"
    assert (await client.get(f"/api/campaigns/{cid}/export")).status_code == 401
    assert (await client.post(f"/api/campaigns/{cid}/start")).status_code == 401
    admin = {"Authorization": "Bearer admin"}
    full = (await client.get(f"/api/campaigns/{cid}/contacts", headers=admin)).json()["contacts"][0]
    assert full["phone"] == "+919876543210"
