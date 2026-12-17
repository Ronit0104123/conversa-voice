from datetime import datetime

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import demo_tools
from app.api.demo_tools import common, leads, orders

# Monday 12 October 2026, 08:10 in Kolkata.
NOW = datetime(2026, 10, 12, 8, 10, tzinfo=common.TZ)

app = FastAPI()
app.include_router(demo_tools.router)


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(common, "now", lambda: NOW)
    demo_tools.reset_demo_state()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    demo_tools.reset_demo_state()


async def call(client, tool: str, variables: dict | None = None, **arguments) -> dict:
    """POST the way the runtime does: the webhook body with tool/arguments/call."""
    body = {"tool": tool, "arguments": arguments, "call": {"id": "c1", "agent_id": "demo", "variables": variables or {}}}
    r = await client.post(f"/api/demo-tools/{tool}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def test_lists_tool_definitions(client):
    tools = (await client.get("/api/demo-tools")).json()["tools"]
    assert [t["name"] for t in tools] == [
        "check_availability", "book_appointment", "save_lead", "reserve_table", "update_order",
    ]
    assert all(t["url"].endswith(f"/api/demo-tools/{t['name']}") for t in tools)


async def test_check_availability_is_deterministic(client):
    first = await call(client, "check_availability")
    assert first == await call(client, "check_availability")
    slots = first["slots"]
    assert [s["slot_id"] for s in slots] == ["2026-10-12T09:00", "2026-10-12T11:00"]
    assert slots[0]["starts_at"] == "2026-10-12T09:00:00+05:30"
    assert slots[0]["spoken"] == "Monday, October 12 at 9 AM"


async def test_each_call_has_its_own_calendar(client):
    async def first_slot(call_id: str) -> str:
        body = {"tool": "check_availability", "arguments": {}, "call": {"id": call_id}}
        return (await client.post("/api/demo-tools/check_availability", json=body)).json()["slots"][0]["slot_id"]

    booked = {"tool": "book_appointment", "arguments": {"slot_id": "2026-10-12T09:00", "name": "Asha"}, "call": {"id": "a"}}
    assert (await client.post("/api/demo-tools/book_appointment", json=booked)).json()["booked"] is True
    assert await first_slot("a") == "2026-10-12T10:00"  # taken in this call
    assert await first_slot("b") == "2026-10-12T09:00"  # another call still sees it free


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
    assert (await call(client, "save_lead", company="Acme"))["error"] == "missing_name"
    result = await call(client, "save_lead", name="Ravi", company="Acme", need="Support line", budget="5k")
    assert result == {"saved": True}
    assert leads.leads == [{"name": "Ravi", "company": "Acme", "need": "Support line", "budget": "5k"}]


async def test_save_lead_qualification_fields(client):
    ok = await call(client, "save_lead", name="Ana", interest="Hot", next_step="meeting_booked", decision_maker="self")
    assert ok == {"saved": True}
    assert leads.leads[-1] == {"name": "Ana", "decision_maker": "self", "interest": "hot", "next_step": "meeting_booked"}
    assert (await call(client, "save_lead", name="Ana", interest="lukewarm"))["error"] == "invalid_interest"
    assert (await call(client, "save_lead", name="Ana", next_step="later"))["error"] == "invalid_next_step"
    assert len(leads.leads) == 1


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
    p = common.parse_time
    assert [str(p(v)) for v in ("19:30", "7:30 PM", "7pm", "7.30 p.m.", "12 am", "12 PM")] == [
        "19:30:00", "19:30:00", "19:00:00", "19:30:00", "00:00:00", "12:00:00",
    ]
    assert p("25:00") is None and p("13 pm") is None and p("soon") is None


async def test_update_order_confirm_and_cancel(client):
    ok = await call(client, "update_order", order_id="ZV1", action="Confirm")
    assert ok == {"updated": True, "order_id": "ZV1", "status": "confirmed"}
    changed = await call(client, "update_order", order_id="ZV1", action="cancel", reason="ordered by mistake")
    assert changed["status"] == "cancelled"
    order = orders.orders["ZV1"]
    assert order["cancel_reason"] == "ordered by mistake"
    assert [h["action"] for h in order["history"]] == ["confirm", "cancel"]


async def test_update_order_takes_order_id_from_call_variables(client):
    ok = await call(client, "update_order", variables={"order_id": "ZV9"}, action="confirm")
    assert ok["order_id"] == "ZV9"
    assert (await call(client, "update_order", action="confirm"))["error"] == "missing_order_id"


async def test_update_order_reschedule_window(client):
    ok = await call(client, "update_order", order_id="ZV2", action="reschedule", delivery_date="2026-10-15")
    assert ok["status"] == "rescheduled"
    assert ok["delivery_date"] == "2026-10-15" and ok["delivery_spoken"] == "Thursday, October 15"
    for bad in ("2026-10-12", "2026-10-20", "2026-10-01"):
        r = await call(client, "update_order", order_id="ZV2", action="reschedule", delivery_date=bad)
        assert r["error"] == "date_out_of_range", bad
    assert (await call(client, "update_order", order_id="ZV2", action="reschedule"))["error"] == "missing_delivery_date"
    assert (await call(client, "update_order", order_id="ZV2", action="reschedule", delivery_date="kal"))["error"] == "missing_delivery_date"
    # The failed attempts didn't change the order.
    assert orders.orders["ZV2"]["delivery_date"] == "2026-10-15"


async def test_update_order_validation(client):
    assert (await call(client, "update_order", order_id="ZV3", action="refund"))["error"] == "invalid_action"
    assert (await call(client, "update_order", order_id="ZV3", action="update_address", address="Pune"))["error"] == "missing_address"
    ok = await call(client, "update_order", order_id="ZV3", action="update_address", address="B-4, Lake View, Kothrud, Pune")
    assert ok["status"] == "address_updated"
    assert "ZV3" in orders.orders and orders.orders["ZV3"]["address"].startswith("B-4")
    for raw in (b"not json", b"[1]", b""):
        r = await client.post("/api/demo-tools/update_order", content=raw)
        assert r.status_code == 200 and r.json()["error"] == "missing_order_id"


async def test_live_calls_reach_demo_tools_in_process():
    import httpx

    from app.agents.templates import public_api_url
    from app.api.demo_tools.local import DemoToolsTransport, shared_transport

    closed = []

    async def note_close():
        closed.append(True)

    transport = shared_transport()
    assert transport is shared_transport()
    transport._network.aclose = note_close
    url = f"{public_api_url()}/api/demo-tools/update_order"
    body = {"tool": "update_order", "arguments": {"order_id": "ZV9", "action": "confirm"}, "call": {"id": "c", "variables": {}}}
    for _ in range(2):  # each tool call's client closes its transport; the shared one stays open
        async with httpx.AsyncClient(transport=transport) as client:
            r = await client.post(url, json=body)
            assert r.status_code == 200 and r.json()["status"] == "confirmed"
    assert closed == []

    own = DemoToolsTransport()
    own._network.aclose = note_close
    await own.aclose()
    assert closed == [True]


@pytest.mark.parametrize("size", ["infinity", "-inf", "NaN", "1e999", 2.5, -1, 0])
async def test_invalid_party_sizes_never_book_or_raise(client, size):
    result = await call(client, "reserve_table", date="2026-10-13", time="19:00", party_size=size, name="Mehta")
    assert result["error"] == "invalid_party_size"


async def test_wrong_order_cannot_be_changed_by_the_model(client):
    args = {"variables": {"order_id": "ZV1001"}, "action": "cancel"}
    assert (await call(client, "update_order", order_id="ZV1002", **args))["error"] == "wrong_order"
    assert not orders.orders
    assert (await call(client, "update_order", order_id="zv1001", **args))["order_id"] == "ZV1001"


@pytest.mark.parametrize("scheduled", ["Tuesday", "tomorrow", "2026-10-13"])
async def test_accepting_scheduled_delivery_is_not_a_reschedule(client, scheduled):
    variables = {"order_id": "SAME_DAY", "delivery_date": scheduled}
    result = await call(client, "update_order", variables=variables, action="reschedule", delivery_date="2026-10-13")
    assert result["error"] == "unchanged_delivery_date"
    assert "SAME_DAY" not in orders.orders
    result = await call(client, "update_order", variables=variables, action="confirm")
    assert result["status"] == "confirmed"


async def test_rescheduled_order_can_be_returned_to_original_day(client):
    variables = {"order_id": "BACK", "delivery_date": "Tuesday"}
    for day in ("2026-10-15", "2026-10-13"):
        result = await call(client, "update_order", variables=variables, action="reschedule", delivery_date=day)
        assert result["delivery_date"] == day
