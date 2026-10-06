"""Tool handlers enforce the safety rails without relying on the LLM."""
from types import SimpleNamespace

import pytest

from app.agent import tools
from app.agent.state import CallState
from app.core.store import init_db


class FakeContext:
    def __init__(self):
        self.messages = []

    def get_messages(self):
        return self.messages

    def caller_says(self, text):
        self.messages.append({"role": "user", "content": text})


def make_params(state: CallState):
    results = []

    async def result_callback(result, properties=None):
        results.append(result)

    params = SimpleNamespace(
        app_resources=state, result_callback=result_callback, pipeline_worker=None, llm=None, context=FakeContext()
    )
    return params, results


@pytest.fixture
async def state():
    await init_db()
    return CallState(session_id="test-session")


async def test_booking_requires_verification(state):
    params, results = make_params(state)
    await tools.book_appointment(params, slot_id="dr-patel|2030-01-01T09:00", visit_type="follow_up", reason="x")
    assert results[-1]["error"] == "not_verified"


async def test_verify_unknown_patient(state):
    params, results = make_params(state)
    params.context.caller_says("Nobody Here, 1990")
    await tools.verify_patient(params, "1990-01-01", "Nobody", "Here")
    assert results[-1]["found"] is False
    assert not state.verified


async def test_bad_date_is_reported_not_raised(state):
    params, results = make_params(state)
    params.context.caller_says("Jordan Lee")
    await tools.verify_patient(params, "March 3rd", "Jordan", "Lee")
    assert "error" in results[-1]


async def test_invented_name_is_rejected(state):
    params, results = make_params(state)
    params.context.caller_says("Okay, uh, my name is")
    await tools.verify_patient(params, "2004-04-01", "John", "Doe")
    assert results[-1]["error"] == "name_not_heard"


async def test_full_booking_flow(state):
    params, results = make_params(state)
    params.context.caller_says("It's Jordan Lee, born March 3rd 1988")
    await tools.verify_patient(params, "1988-03-03", "Jordan", "lee")
    assert results[-1]["found"] is True and state.verified

    await tools.check_availability(params, visit_type="annual_physical", time_of_day="morning")
    slots = results[-1]["slots"]
    assert slots and all(s["starts_at"][11:13] < "12" for s in slots)

    # Consent guard: can't book in the same turn the slots were offered.
    await tools.book_appointment(params, slot_id=slots[0]["slot_id"], visit_type="annual_physical", reason="physical")
    assert results[-1]["error"] == "caller_has_not_chosen"
    # Small talk or a stray fragment doesn't count as choosing a time.
    params.context.caller_says("Hello.")
    params.context.caller_says("3.")
    await tools.book_appointment(params, slot_id=slots[0]["slot_id"], visit_type="annual_physical", reason="physical")
    assert results[-1]["error"] == "caller_has_not_chosen"
    params.context.caller_says("The first one works.")

    # Can't book a slot the agent never offered.
    await tools.book_appointment(params, slot_id="dr-patel|2031-01-07T09:00", visit_type="annual_physical", reason="physical")
    assert results[-1]["error"] == "unknown_slot"

    slot = slots[0]
    await tools.book_appointment(params, slot_id=slot["slot_id"], visit_type="annual_physical", reason="physical")
    assert results[-1]["booked"] is True

    # Same slot can't be double-booked.
    await tools.book_appointment(params, slot_id=slot["slot_id"], visit_type="annual_physical", reason="physical")
    assert results[-1]["error"] == "slot_taken"

    assert state.record.outcome == "booked"
    assert [s["code"] for s in state.record.stages] == ["verified", "slots_offered", "booked"]
    assert any(a["kind"] == "booked" for a in state.actions)


async def test_cancel_only_own_appointments(state):
    params, results = make_params(state)
    params.context.caller_says("Priya Shah, November 21 1975")
    await tools.verify_patient(params, "1975-11-21", "Priya", "Shah")
    upcoming = results[-1]["upcoming_appointments"]
    assert upcoming
    params.context.caller_says("Please cancel my physical")
    await tools.cancel_appointment(params, appointment_id="someone-elses")
    assert results[-1]["error"] == "not_found"
    await tools.cancel_appointment(params, appointment_id=upcoming[0]["appointment_id"])
    assert results[-1]["cancelled"] is True


async def test_choice_must_match_the_slot(state):
    from datetime import datetime

    params, results = make_params(state)
    params.context.caller_says("Jordan Lee, 1988")
    await tools.verify_patient(params, "1988-03-03", "Jordan", "Lee")
    await tools.check_availability(params, visit_type="annual_physical")
    first, second = results[-1]["slots"]
    day2 = datetime.fromisoformat(second["starts_at"]).strftime("%A")
    params.context.caller_says(f"{day2} please")
    # Caller named the second slot's day → booking the first must be refused...
    if datetime.fromisoformat(first["starts_at"]).strftime("%A") != day2:
        await tools.book_appointment(params, slot_id=first["slot_id"], visit_type="annual_physical", reason="x")
        assert results[-1]["error"] == "caller_has_not_chosen"
    # ...and booking the one they named succeeds.
    await tools.book_appointment(params, slot_id=second["slot_id"], visit_type="annual_physical", reason="x")
    assert results[-1]["booked"] is True


async def test_registration_is_idempotent(state):
    params, results = make_params(state)
    params.context.caller_says("Ronit Jain, born April 1 2004, I'm new")
    await tools.register_new_patient(params, "Ronit", "Jain", "2004-04-01", "9999999999")
    assert results[-1]["error"] == "verify_first"
    await tools.verify_patient(params, "2004-04-01", "Ronit", "Jain")
    assert results[-1]["found"] is False
    await tools.register_new_patient(params, "Ronit", "Jain", "2004-04-01", "9999999999")
    first_id = state.patient_id
    await tools.register_new_patient(params, "Ronit", "Jain", "2004-04-01", "9999999999")
    assert results[-1]["already_registered"] is True
    assert state.patient_id == first_id
    assert sum(1 for a in state.actions if a["title"] == "New patient registered") == 1


async def test_cannot_hang_up_until_caller_is_done(state):
    params, results = make_params(state)
    params.context.caller_says("I need to book something")
    await tools.end_call(params, farewell="Bye!")
    assert results[-1]["error"] == "caller_not_done"


async def test_verify_by_phone_when_name_is_misheard(state):
    params, results = make_params(state)
    # ASR mangled the name, but the mobile number + date of birth identify the chart.
    params.context.caller_says("It's Jordan Lea, my number is 415 555 0181, born March 3 1988")
    await tools.verify_patient(params, "1988-03-03", "Jordan", "Lea", phone_number="4155550181")
    assert results[-1]["found"] is True and state.verified


async def test_phone_must_be_heard(state):
    params, results = make_params(state)
    params.context.caller_says("born March 3 1988")
    await tools.verify_patient(params, "1988-03-03", phone_number="4155550181")
    assert results[-1]["error"] == "number_not_heard"
