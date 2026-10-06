"""
Conversa Ai — tools the front-desk agent can call.

Pipecat builds each tool's JSON schema from the function signature and the
Google-style docstring, so the docstrings below ARE the tool descriptions the
LLM sees. Keep them precise.

Safety rails live here, not just in the prompt:
  - Nothing patient-specific is read or changed until verify_patient succeeds.
  - book/reschedule only accept slot_ids this call actually offered.
  - Results sent to the browser are sanitized action cards (no DOB, no meds).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, Optional

import structlog
from pipecat.adapters.schemas.direct_function import tool_options
from pipecat.frames.frames import EndWorkerFrame, FunctionCallResultProperties, TTSSpeakFrame
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.services.llm_service import FunctionCallParams

from app.agent.state import CallState
from app.clinic import scheduler
from app.config import get_clinic_config

logger = structlog.get_logger(__name__)

VISIT_TYPES = "annual_physical, follow_up, sick_visit, new_patient, telehealth, vaccination"


# ── helpers ───────────────────────────────────────────────────────────────────

def _state(params: FunctionCallParams) -> CallState:
    return params.app_resources


def _parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except (ValueError, AttributeError):
        raise ValueError(f"{field} must be YYYY-MM-DD, got {value!r}")


async def _action(
    params: FunctionCallParams,
    kind: str,
    title: str,
    detail: str = "",
    outcome: Optional[str] = None,
    stage: Optional[str] = None,
) -> None:
    """Record a sanitized action card on the call report + show it live in the web UI."""
    state = _state(params)
    card = {"type": "action", "kind": kind, "title": title, "detail": detail}
    state.actions.append(card)
    record = state.record
    if stage:
        record.mark_stage(stage)
    if outcome:
        record.set_outcome(outcome)
    record.patient_id = state.patient_id or record.patient_id
    record.add_line("tool", title, data=card)
    if params.pipeline_worker is not None:
        await params.pipeline_worker.queue_frames([RTVIServerMessageFrame(data=card)])


def _user_turns(params: FunctionCallParams) -> int:
    """How many caller messages are in the conversation so far."""
    try:
        return sum(1 for m in params.context.get_messages() if m.get("role") == "user")
    except Exception:
        return 0


def _user_text_since(params: FunctionCallParams, turn: int) -> str:
    """Everything the caller said after their `turn`-th message, lower-cased."""
    try:
        users = [str(m.get("content", "")) for m in params.context.get_messages() if m.get("role") == "user"]
    except Exception:
        return ""
    return " ".join(users[turn:]).lower()


_NUM_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
_MINUTE_WORDS = {0: "", 10: "ten", 15: "fifteen", 20: "twenty", 30: "thirty", 40: "forty", 45: "forty five", 50: "fifty"}
_ORDINALS = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
             "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth",
             "eighteenth", "nineteenth", "twentieth", "twenty first", "twenty second", "twenty third",
             "twenty fourth", "twenty fifth", "twenty sixth", "twenty seventh", "twenty eighth",
             "twenty ninth", "thirtieth", "thirty first"]
_AFFIRM = re.compile(r"\b(yes|yeah|yep|yup|sure|ok|okay|works|fine|perfect|great|sounds good|book it|that one|please do|haan|ha|theek)\b")
_CLOSING = re.compile(r"\b(no|nope|nothing|that'?s (all|it|everything)|bye|goodbye|thank(s| you)|dhanyavad|shukriya)\b")


def _slot_phrases(slot: Dict[str, Any]) -> list[re.Pattern]:
    """Phrases a caller would use to pick this specific slot."""
    dt = datetime.fromisoformat(slot["starts_at"])
    h = dt.hour % 12 or 12
    ampm = "am" if dt.hour < 12 else "pm"
    m = dt.minute
    pats = [dt.strftime("%A").lower(), dt.strftime("%a").lower()]  # monday / mon
    # times: "2:40", "2 40", "two forty", "2 pm", "two o'clock"
    if m:
        pats += [f"{h}:{m:02d}", f"{h} {m:02d}", f"{h}{m:02d}"]
        if m in _MINUTE_WORDS:
            pats.append(f"{_NUM_WORDS[h]} {_MINUTE_WORDS[m]}")
    else:
        pats += [f"{h} ?{ampm}", f"{h} ?o'?clock", f"{_NUM_WORDS[h]} ?(o'?clock|{ampm}|a m|p m)"]
    pats += [rf"{h}(:{m:02d})? ?{ampm}", rf"{h}(:{m:02d})? ?{ampm[0]}\.? ?m"]
    # day of month: "the 5th", "fifth" (bare numbers are too easily noise)
    d = dt.day
    suffix = "th" if 11 <= d <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
    pats += [f"{d}{suffix}", _ORDINALS[d]]
    # position in the offer: "the first one" / "the second one"
    pos = slot.get("position", 0)
    pats += [["first", "1st", "earlier", "former"], ["second", "2nd", "later", "latter", "last"]][min(pos, 1)]
    return [re.compile(rf"\b{p}\b") for p in pats if p]


def _awaiting_choice(params: FunctionCallParams, slot_id: str) -> Optional[Dict[str, Any]]:
    """Consent guard: only book a slot the caller actually picked, in their own words,
    after it was offered. Small talk ("hello") or a stray "3." never counts."""
    offered = _state(params).offered_slots.get(slot_id)
    if offered is None:
        return {"error": "unknown_slot", "instruction": "Only use a slot_id returned by check_availability on this call."}
    said = _user_text_since(params, offered.get("offered_at_turn", 0))
    chose = any(p.search(said) for p in _slot_phrases(offered))
    if not chose and offered.get("batch_size", 2) == 1:
        chose = bool(_AFFIRM.search(said))
    if params.context is None:  # unit tests without a conversation
        chose = True
    if not chose:
        return {
            "error": "caller_has_not_chosen",
            "instruction": "Don't book yet. The caller hasn't clearly picked one of the offered times. "
            "Briefly repeat the options and ask which one they'd like.",
        }
    return None


def _caller_said(params: FunctionCallParams, *names: str) -> bool:
    """Guard against invented identities: the name must appear in what the caller said."""
    try:
        heard = " ".join(
            str(m.get("content", "")) for m in params.context.get_messages() if m.get("role") == "user"
        ).lower()
    except Exception:
        return True  # no context available (unit tests without one) → don't block
    heard = heard.replace("-", " ")
    return all(n.strip().lower().replace("-", " ") in heard for n in names if n and n.strip())


def _caller_said_digits(params: FunctionCallParams, number: str) -> bool:
    """The last 4 digits of `number` must appear in what the caller said."""
    want = re.sub(r"\D", "", number)[-4:]
    try:
        heard = " ".join(
            str(m.get("content", "")) for m in params.context.get_messages() if m.get("role") == "user"
        )
    except Exception:
        return True
    return len(want) == 4 and want in re.sub(r"\D", "", heard)


def _caller_speaks_english(params: FunctionCallParams) -> bool:
    """False if the caller's latest message contains Devanagari (Hindi): let the LLM reply."""
    try:
        last = next(
            (str(m.get("content", "")) for m in reversed(params.context.get_messages()) if m.get("role") == "user"),
            "",
        )
    except Exception:
        return True
    return not any("\u0900" <= ch <= "\u097f" for ch in last)


async def _reply(params: FunctionCallParams, result: Dict[str, Any], say: str) -> None:
    """Finish a tool call by speaking a fixed confirmation immediately.

    Skips the second LLM round trip after a tool (0.7–1.5 s on the free model)
    and keeps dates/times worded consistently. Falls back to letting the LLM
    phrase the reply when there's no live pipeline (unit tests) or the caller
    is speaking Hindi.
    """
    if params.llm is None or not _caller_speaks_english(params):
        await params.result_callback(result)
        return
    await params.result_callback({**result, "already_said": say}, properties=FunctionCallResultProperties(run_llm=False))
    await params.llm.push_frame(TTSSpeakFrame(say))


def _need_verification() -> Dict[str, Any]:
    return {
        "error": "not_verified",
        "instruction": "Verify the caller first: ask for their full name and date of birth, then call verify_patient.",
    }


# ── identity ──────────────────────────────────────────────────────────────────

async def verify_patient(
    params: FunctionCallParams,
    date_of_birth: str,
    first_name: str = "",
    last_name: str = "",
    phone_number: str = "",
):
    """Look up an existing patient. Required before reading or changing any appointment, refill or record. Needs the date of birth plus either the caller's full name or the mobile number on their chart.

    Args:
        date_of_birth: Date of birth in YYYY-MM-DD format.
        first_name: Caller's first name as they said it (empty if not given).
        last_name: Caller's last name as they said it (empty if not given).
        phone_number: Mobile number registered with the clinic, digits only (empty if not given).
    """
    state = _state(params)
    try:
        dob = _parse_date(date_of_birth, "date_of_birth")
    except ValueError as e:
        await params.result_callback({"error": str(e)})
        return

    patient = None
    if phone_number:
        if not _caller_said_digits(params, phone_number):
            await params.result_callback(
                {"error": "number_not_heard", "instruction": "Ask the caller for their mobile number; never guess it."}
            )
            return
        patient = next((p for p in await scheduler.find_patients_by_phone(phone_number) if p.dob == dob), None)
    if patient is None and state.phone_match_id:
        # Caller ID matched a chart at call start; the spoken date of birth confirms it.
        match = await scheduler.get_patient(state.phone_match_id)
        patient = match if match and match.dob == dob else None
    if patient is None and last_name:
        if not _caller_said(params, last_name):
            await params.result_callback(
                {
                    "error": "name_not_heard",
                    "instruction": "The caller hasn't said this name. Ask for their name; never guess or use placeholders.",
                }
            )
            return
        patient = await scheduler.find_patient(last_name, dob, first_name)
    if patient is None and not (last_name or phone_number):
        await params.result_callback(
            {"error": "need_name_or_phone", "instruction": "Ask for their full name (or registered mobile number) too."}
        )
        return

    if not patient:
        state.not_found_at_turn = _user_turns(params)
        await _action(params, "verify", "Patient not found", "Offered to register as new", stage="not_found")
        await params.result_callback(
            {
                "found": False,
                "instruction": (
                    "No match. Read back the name and date of birth you heard and ask if they're right, or ask for the "
                    "mobile number registered with the clinic. Never ask them to spell letter by letter. "
                    "If it still doesn't match, offer to register them as a new patient."
                ),
            }
        )
        return

    state.patient_id = patient.id
    state.patient_first_name = patient.first_name
    state.verified_at_turn = _user_turns(params)
    clinic = get_clinic_config()
    pcp = clinic.provider_by_id(patient.primary_provider_id or "")
    upcoming = await scheduler.upcoming_for_patient(patient.id)
    await _action(params, "verify", "Identity verified", f"{patient.first_name} {patient.last_name[0]}.", stage="verified")
    await params.result_callback(
        {
            "found": True,
            "first_name": patient.first_name,
            "insurance_on_file": patient.insurance,
            "primary_provider": pcp.name if pcp else None,
            "primary_provider_id": pcp.id if pcp else None,
            "active_medications": patient.medications or [],
            "upcoming_appointments": [
                {
                    "appointment_id": a.id,
                    "when": scheduler.spoken_datetime(a.starts_at),
                    "provider": (clinic.provider_by_id(a.provider_id) or pcp).name,
                    "visit_type": a.visit_type,
                }
                for a in upcoming
            ],
        }
    )


async def register_new_patient(
    params: FunctionCallParams,
    first_name: str,
    last_name: str,
    date_of_birth: str,
    phone_number: str,
    insurance: str = "",
):
    """Create a chart for a new patient so they can be booked. Only use after verify_patient found no match and the caller confirmed they are new.

    Args:
        first_name: Patient's first name.
        last_name: Patient's last name (spelled if the caller spelled it).
        date_of_birth: Date of birth in YYYY-MM-DD format.
        phone_number: Best callback number, digits only.
        insurance: Insurance carrier name, or "self-pay". Empty if unknown.
    """
    state = _state(params)
    if state.registered_patient_id:  # already registered on this call: never create a second chart
        await params.result_callback(
            {"registered": True, "already_registered": True, "first_name": state.patient_first_name,
             "instruction": "This caller is already registered. Continue with booking."}
        )
        return
    if state.not_found_at_turn is None:
        await params.result_callback(
            {"error": "verify_first", "instruction": "Call verify_patient first; only register if no chart is found."}
        )
        return
    if not _caller_said(params, last_name):
        await params.result_callback(
            {"error": "name_not_heard", "instruction": "Ask the caller for their name; never guess."}
        )
        return
    try:
        dob = _parse_date(date_of_birth, "date_of_birth")
    except ValueError as e:
        await params.result_callback({"error": str(e)})
        return
    existing = await scheduler.find_patient(last_name, dob, first_name)
    patient = existing or await scheduler.create_patient(first_name, last_name, dob, phone_number, insurance or None)
    state.patient_id = state.registered_patient_id = patient.id
    state.patient_first_name = patient.first_name
    state.verified_at_turn = _user_turns(params)
    if not existing:
        await _action(params, "verify", "New patient registered", f"{patient.first_name} {patient.last_name[0]}.", stage="registered")
    await params.result_callback(
        {"registered": True, "first_name": patient.first_name, "note": get_clinic_config().new_patient_notes}
    )


# ── scheduling ────────────────────────────────────────────────────────────────

async def check_availability(
    params: FunctionCallParams,
    visit_type: str,
    earliest_date: str = "",
    latest_date: str = "",
    time_of_day: str = "any",
    provider_id: str = "",
):
    """Find open appointment slots. Returns up to two options; offer both to the caller.

    Args:
        visit_type: One of annual_physical, follow_up, sick_visit, new_patient, telehealth, vaccination.
        earliest_date: First acceptable date, YYYY-MM-DD. Empty means today.
        latest_date: Last acceptable date, YYYY-MM-DD. Empty means two weeks after earliest_date.
        time_of_day: "morning", "afternoon" or "any".
        provider_id: A provider id from the clinic directory if the caller asked for someone specific, else empty.
    """
    state = _state(params)
    clinic = get_clinic_config()
    if visit_type not in clinic.visit_types:
        await params.result_callback({"error": f"visit_type must be one of: {VISIT_TYPES}"})
        return
    try:
        earliest = _parse_date(earliest_date, "earliest_date") if earliest_date else None
        latest = _parse_date(latest_date, "latest_date") if latest_date else None
    except ValueError as e:
        await params.result_callback({"error": str(e)})
        return

    slots = await scheduler.find_slots(
        visit_type=visit_type,
        provider_id=provider_id or None,
        earliest=earliest,
        latest=latest,
        time_of_day=time_of_day if time_of_day in ("morning", "afternoon") else "any",
        limit=2,
    )
    if not slots:
        await _action(params, "search", "No openings in that window", visit_type.replace("_", " "), stage="no_slots")
        await params.result_callback(
            {"slots": [], "instruction": "Nothing open in that window. Offer to widen the dates or try another provider."}
        )
        return

    offered = [s.to_dict() for s in slots]
    turn = _user_turns(params)
    for i, s in enumerate(offered):
        state.offered_slots[s["slot_id"]] = {
            **s, "visit_type": visit_type, "offered_at_turn": turn, "position": i, "batch_size": len(offered)
        }
    await _action(
        params,
        "search",
        f"Found {len(offered)} openings",
        " · ".join(s.starts_at.strftime("%a %b %-d, %-I:%M %p") for s in slots),
        stage="slots_offered",
    )
    if len(slots) == 1:
        say = f"I have {slots[0].to_dict()['spoken']} with {slots[0].provider_name}. Does that work for you?"
    elif slots[0].provider_name == slots[1].provider_name:
        say = (
            f"I have {offered[0]['spoken']} or {offered[1]['spoken']}, both with {slots[0].provider_name}. "
            "Which works better?"
        )
    else:
        say = (
            f"I have {offered[0]['spoken']} with {slots[0].provider_name}, or {offered[1]['spoken']} "
            f"with {slots[1].provider_name}. Which works better?"
        )
    await _reply(params, {"slots": offered}, say)


async def book_appointment(params: FunctionCallParams, slot_id: str, visit_type: str, reason: str):
    """Book one of the slots returned by check_availability, after the caller has explicitly agreed to it.

    Args:
        slot_id: The exact slot_id from check_availability.
        visit_type: The visit type used in check_availability.
        reason: Short reason for the visit in the caller's words (no diagnoses).
    """
    state = _state(params)
    if not state.verified:
        await params.result_callback(_need_verification())
        return
    if problem := _awaiting_choice(params, slot_id):
        await params.result_callback(problem)
        return
    provider_id, starts_at = scheduler.parse_slot_id(slot_id)
    if not await scheduler.is_slot_open(provider_id, starts_at):
        await params.result_callback(
            {"error": "slot_taken", "instruction": "That time was just taken. Apologize and run check_availability again."}
        )
        return

    try:
        appt = await scheduler.book(
            patient_id=state.patient_id,
            provider_id=provider_id,
            starts_at=starts_at,
            visit_type=visit_type,
            reason=reason,
            session_id=state.session_id,
        )
    except scheduler.SlotTaken:
        await params.result_callback(
            {"error": "slot_taken", "instruction": "That time was just taken. Apologize and run check_availability again."}
        )
        return
    provider = get_clinic_config().provider_by_id(provider_id)
    when = scheduler.spoken_datetime(starts_at)
    await _action(params, "booked", "Appointment booked", f"{when} · {provider.name}", outcome="booked", stage="booked")
    await _reply(
        params,
        {"booked": True, "appointment_id": appt.id, "when": when, "provider": provider.name},
        f"You're all set for {when} with {provider.name}. Is there anything else I can help you with?",
    )


async def cancel_appointment(params: FunctionCallParams, appointment_id: str):
    """Cancel one of the verified caller's upcoming appointments, after they confirm which one.

    Args:
        appointment_id: appointment_id from verify_patient's upcoming_appointments.
    """
    state = _state(params)
    if not state.verified:
        await params.result_callback(_need_verification())
        return
    owned = {a.id for a in await scheduler.upcoming_for_patient(state.patient_id)}
    if appointment_id not in owned:
        await params.result_callback({"error": "not_found", "instruction": "Read back their upcoming appointments and ask which one."})
        return
    said = _user_text_since(params, 0)
    if params.context is not None and not re.search(r"\bcancel", said):
        await params.result_callback(
            {
                "error": "caller_has_not_asked_to_cancel",
                "instruction": "Only cancel when the caller asks to. Confirm the appointment and ask if they want it cancelled.",
            }
        )
        return
    appt = await scheduler.cancel(appointment_id)
    when = scheduler.spoken_datetime(appt.starts_at)
    await _action(params, "cancelled", "Appointment cancelled", when, outcome="cancelled", stage="cancelled")
    await _reply(
        params,
        {"cancelled": True, "when": when},
        f"Your appointment on {when} is cancelled. Would you like to book a new time?",
    )


async def reschedule_appointment(params: FunctionCallParams, appointment_id: str, new_slot_id: str):
    """Move an existing appointment to a new slot from check_availability, after the caller agrees.

    Args:
        appointment_id: appointment_id from verify_patient's upcoming_appointments.
        new_slot_id: The exact slot_id from check_availability.
    """
    state = _state(params)
    if not state.verified:
        await params.result_callback(_need_verification())
        return
    owned = {a.id for a in await scheduler.upcoming_for_patient(state.patient_id)}
    if appointment_id not in owned:
        await params.result_callback({"error": "not_found", "instruction": "Read back their upcoming appointments and ask which one."})
        return
    if problem := _awaiting_choice(params, new_slot_id):
        await params.result_callback(problem)
        return
    provider_id, starts_at = scheduler.parse_slot_id(new_slot_id)
    if not await scheduler.is_slot_open(provider_id, starts_at):
        await params.result_callback({"error": "slot_taken", "instruction": "That time was just taken. Offer another."})
        return
    try:
        await scheduler.move(appointment_id, provider_id, starts_at)
    except scheduler.SlotTaken:
        await params.result_callback({"error": "slot_taken", "instruction": "That time was just taken. Offer another."})
        return
    provider = get_clinic_config().provider_by_id(provider_id)
    when = scheduler.spoken_datetime(starts_at)
    await _action(params, "rescheduled", "Appointment moved", f"{when} · {provider.name}", outcome="rescheduled", stage="rescheduled")
    await _reply(
        params,
        {"rescheduled": True, "when": when, "provider": provider.name},
        f"Done. Your appointment is now {when} with {provider.name}. Is there anything else I can help with?",
    )


# ── refills & escalation ──────────────────────────────────────────────────────

async def request_prescription_refill(params: FunctionCallParams, medication: str, pharmacy: str):
    """Send a refill request to the patient's provider for review. Never promise approval.

    Args:
        medication: Medication name and strength as the caller said it.
        pharmacy: Pharmacy name and location (e.g. "Walgreens on University Ave").
    """
    state = _state(params)
    if not state.verified:
        await params.result_callback(_need_verification())
        return
    await _action(params, "refill", "Refill request sent", f"{medication} → {pharmacy}", outcome="refill", stage="refill_requested")
    await _reply(
        params,
        {"submitted": True, "turnaround": "reviewed within two business days"},
        f"I've sent the refill request for {medication} to {pharmacy}. Your provider usually reviews it "
        "within two business days, and the pharmacy will let you know. Anything else?",
    )


@tool_options(cancel_on_interruption=False)
async def transfer_to_staff(params: FunctionCallParams, department: str, reason: str, urgent: bool = False):
    """Hand the caller to a human team, who call them back. Use for clinical questions, symptoms that need a nurse, billing disputes, records requests, or whenever the caller asks for a person. This ends the call.

    Args:
        department: One of "clinical", "billing", "records", "general".
        reason: One-line summary for the staff member (no more PHI than needed).
        urgent: True when the caller describes symptoms that should be assessed today.
    """
    state = _state(params)
    clinic = get_clinic_config()
    dest = clinic.escalation.get(department, clinic.escalation.get("general", "front desk"))
    await _action(
        params,
        "transfer",
        f"Callback requested → {dest}",
        ("URGENT · " if urgent else "") + reason,
        outcome="transferred",
        stage="transferred_urgent" if urgent else "transferred",
    )
    if urgent:
        say = (
            f"If this is an emergency, please hang up and call {clinic.emergency_number} now. "
            f"I've flagged this as urgent for our {dest}, and they'll call you back right away. Take care."
        )
    else:
        say = f"I've passed this to our {dest}, and someone will call you back shortly. Thank you for calling, goodbye!"
    state.ending = True
    if params.llm is None:
        await params.result_callback({"transferring": True, "destination": dest})
        return
    await params.result_callback(
        {"callback_requested": True, "destination": dest, "already_said": say},
        properties=FunctionCallResultProperties(run_llm=False),
    )
    await params.llm.push_frame(TTSSpeakFrame(say))
    await params.llm.push_frame(EndWorkerFrame(reason="handed to staff"))


@tool_options(cancel_on_interruption=False)
async def end_call(params: FunctionCallParams, farewell: str):
    """End the call after the caller confirms they need nothing else.

    Args:
        farewell: A short, warm goodbye to speak before hanging up.
    """
    state = _state(params)
    if params.context is not None:
        try:
            last = next(
                (str(m.get("content", "")) for m in reversed(params.context.get_messages()) if m.get("role") == "user"),
                "",
            ).lower()
        except Exception:
            last = ""
        if not _CLOSING.search(last):
            await params.result_callback(
                {
                    "error": "caller_not_done",
                    "instruction": "Don't hang up: the caller hasn't said they're finished. Ask if there's anything else.",
                }
            )
            return
    state.ending = True
    await _action(params, "end", "Call wrapped up", "", stage="ended_by_agent")
    await params.result_callback({"ended": True}, properties=FunctionCallResultProperties(run_llm=False))
    await params.llm.push_frame(TTSSpeakFrame(farewell))
    await params.llm.push_frame(EndWorkerFrame(reason="call completed"))


ALL_TOOLS = [
    verify_patient,
    register_new_patient,
    check_availability,
    book_appointment,
    reschedule_appointment,
    cancel_appointment,
    request_prescription_refill,
    transfer_to_staff,
    end_call,
]
