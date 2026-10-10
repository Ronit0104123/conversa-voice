import json
from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import demo_tools
from app.api.main import app
from app.core.store import LeadRepo, init_db

# Monday 12 October 2026, 08:10 in Kolkata.
NOW = datetime(2026, 10, 12, 8, 10, tzinfo=demo_tools.TZ)


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(demo_tools, "_now", lambda: NOW)
    demo_tools.reset_demo_state()
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    demo_tools.reset_demo_state()


async def call(client, tool: str, **arguments) -> dict:
    """POST the way the runtime does: the webhook body with tool/arguments/call."""
    body = {"tool": tool, "arguments": arguments, "call": {"id": "c1", "agent_id": "demo", "variables": {}}}
    r = await client.post(f"/api/demo-tools/{tool}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def test_lists_tool_definitions(client):
    tools = (await client.get("/api/demo-tools")).json()["tools"]
    assert [t["name"] for t in tools] == ["check_availability", "book_appointment", "save_lead", "reserve_table"]
    assert all(t["url"].endswith(f"/api/demo-tools/{t['name']}") for t in tools)


async def test_check_availability_is_deterministic(client):
    first = await call(client, "check_availability")
    assert first == await call(client, "check_availability")
    slots = first["slots"]
    assert [s["slot_id"] for s in slots] == ["2026-10-12T09:00", "2026-10-12T11:00"]
    assert slots[0]["starts_at"] == "2026-10-12T09:00:00+05:30"
    assert slots[0]["spoken"] == "Monday, October 12 at 9 AM"


async def test_time_of_day_and_weekend_rollover(client):
    afternoon = (await call(client, "check_availability", date="2026-10-14", time_of_day="afternoon"))["slots"]
    assert [s["spoken"] for s in afternoon] == ["Wednesday, October 14 at 12 PM", "Wednesday, October 14 at 2 PM"]
    evening = (await call(client, "check_availability", date="2026-10-14", time_of_day="evening"))["slots"]
    assert [s["slot_id"] for s in evening] == ["2026-10-14T17:00"]

    saturday = await call(client, "check_availability", date="2026-10-17")
    assert saturday["slots"][0]["slot_id"] == "2026-10-19T09:00"
    assert "Nothing open on Saturday, October 17" in saturday["note"]


async def test_check_availability_bad_input_never_raises(client):
    assert (await call(client, "check_availability", date="next tuesday"))["error"] == "invalid_date"
    assert (await call(client, "check_availability", date="2026-10-01"))["error"] == "date_in_past"
    odd = await call(client, "check_availability", time_of_day="midnight", date=None)
    assert len(odd["slots"]) == 2
    for raw in (b"not json", b"[1, 2]", b"", b'{"arguments": "x"}'):
        r = await client.post("/api/demo-tools/check_availability", content=raw)
        assert r.status_code == 200 and "slots" in r.json()


async def test_booking_and_slot_taken(client):
    booked = await call(client, "book_appointment", slot_id="2026-10-12T09:00", name="Asha Rao", purpose="Demo")
    assert booked["booked"] is True
    assert booked["confirmation"].startswith("CNV-") and len(booked["confirmation"]) == 8
    assert booked["spoken"].startswith("Monday, October 12 at 9 AM")

    again = await call(client, "book_appointment", slot_id="2026-10-12T09:00", name="Someone Else")
    assert again["error"] == "slot_taken"
    # The booked slot is no longer offered.
    slots = (await call(client, "check_availability"))["slots"]
    assert "2026-10-12T09:00" not in [s["slot_id"] for s in slots]

    demo_tools.reset_demo_state()
    rebooked = await call(client, "book_appointment", slot_id="2026-10-12T09:00", name="Asha Rao")
    assert rebooked["confirmation"] == booked["confirmation"]  # deterministic


async def test_booking_validation(client):
    assert (await call(client, "book_appointment", name="A"))["error"] == "missing_slot_id"
    assert (await call(client, "book_appointment", slot_id="2026-10-12T10:00"))["error"] == "missing_name"
    assert (await call(client, "book_appointment", slot_id="tomorrow", name="A"))["error"] == "invalid_slot"
    assert (await call(client, "book_appointment", slot_id="2026-10-17T10:00", name="A"))["error"] == "invalid_slot"
    assert (await call(client, "book_appointment", slot_id="2026-10-12T19:00", name="A"))["error"] == "invalid_slot"
    assert (await call(client, "book_appointment", slot_id="2026-10-09T10:00", name="A"))["error"] == "slot_in_past"
    # A bare arguments body (no webhook envelope) works too.
    r = await client.post("/api/demo-tools/book_appointment", json={"slot_id": "2026-10-13T10:00", "name": "B"})
    assert r.json()["booked"] is True


async def test_save_lead(client):
    before = await LeadRepo.count()
    assert (await call(client, "save_lead", company="Acme"))["error"] == "missing_name"
    result = await call(client, "save_lead", name="Ravi", company="Acme", need="Support line", budget="5k")
    assert result == {"saved": True}
    assert await LeadRepo.count() == before + 1


async def test_save_lead_stores_json_summary(client, monkeypatch):
    stored = {}

    async def fake_create(**fields):
        stored.update(fields)

    monkeypatch.setattr(LeadRepo, "create", staticmethod(fake_create))
    await call(client, "save_lead", name="Ravi", company="Acme", timeline="Q1", email="ravi@acme.test")
    assert stored["organization"] == "Acme" and stored["email"] == "ravi@acme.test"
    assert json.loads(stored["message"]) == {
        "source": "voice_agent", "name": "Ravi", "company": "Acme", "timeline": "Q1", "email": "ravi@acme.test",
    }


async def test_reserve_table(client):
    ok = await call(client, "reserve_table", date="2026-10-12", time="7:30 pm", party_size=4, name="Mehta")
    assert ok["reserved"] is True and ok["confirmation"].startswith("TBL-")
    assert ok["starts_at"] == "2026-10-12T19:30:00+05:30" and ok["party_size"] == 4
    assert "a table for 4 on Monday, October 12 at 7:30 PM" in ok["spoken"]

    assert (await call(client, "reserve_table", date="2026-10-12", time="16:00", party_size=2, name="A"))["error"] == "closed"
    assert (await call(client, "reserve_table", date="2026-10-12", time="20:00", party_size=20, name="A"))["error"] == "party_too_large"
    assert (await call(client, "reserve_table", date="2026-10-12", time="20:00", party_size="two", name="A"))["error"] == "invalid_party_size"
    assert (await call(client, "reserve_table", date="2026-10-12", time="late", party_size=2, name="A"))["error"] == "invalid_time"
    assert (await call(client, "reserve_table", date="12/10", time="20:00", party_size=2, name="A"))["error"] == "invalid_date"
    assert (await call(client, "reserve_table", date="2026-10-11", time="20:00", party_size=2, name="A"))["error"] == "time_in_past"
    assert (await call(client, "reserve_table", date="2026-10-12", time="20:00", party_size=2))["error"] == "missing_name"

    for i in range(4):
        r = await call(client, "reserve_table", date="2026-10-13", time="20:00", party_size=2, name=f"Guest {i}")
        assert r["reserved"] is True
    full = await call(client, "reserve_table", date="2026-10-13", time="8 PM", party_size=2, name="Late")
    assert full["error"] == "fully_booked"


def test_parse_time():
    p = demo_tools._parse_time
    assert [str(p(v)) for v in ("19:30", "7:30 PM", "7pm", "7.30 p.m.", "12 am", "12 PM")] == [
        "19:30:00", "19:30:00", "19:00:00", "19:30:00", "00:00:00", "12:00:00",
    ]
    assert p("25:00") is None and p("13 pm") is None and p("soon") is None
