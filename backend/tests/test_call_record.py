"""The call report: one `calls` row per call, saved in the background."""
import uuid
from datetime import datetime

import pytest

from app.clinic import scheduler
from app.core.call_record import CallRecord
from app.core.store import CallRepo, init_db
from app.core.writer import CallWriter


@pytest.fixture(autouse=True)
async def db():
    await init_db()


async def test_call_record_round_trip():
    call_id = uuid.uuid4().hex
    record = CallRecord(call_id, channel="phone", caller_number="+14155550181", stack={"llm": "mock"})
    record.start(CallWriter())
    record.mark_stage("connected")
    record.add_line("assistant", "Hi, this is Ava.")
    record.add_line("user", "I'd like to book a physical.")
    record.mark_stage("booked")
    record.set_outcome("info")
    record.set_outcome("booked")  # stronger outcome wins
    record.set_outcome("info")
    record.add_latency(900)
    record.add_latency(1100)
    record.add_stage_latency("llm_ttfb", 400)
    record.add_usage(tts_characters=120, cost_usd=0.001)
    await record.finish()

    row = await CallRepo.get(call_id)
    assert row.outcome == "booked"
    assert row.channel == "phone" and row.turn_count == 1
    assert [s["code"] for s in row.stages] == ["connected", "booked", "ended"]
    assert [line["role"] for line in row.transcript] == ["assistant", "user"]
    assert row.metrics["p50_ms"] == 1000 and row.metrics["stages"]["llm_ttfb"] == 400
    assert row.usage["tts_characters"] == 120
    assert row.duration_secs is not None and row.ended_at is not None


async def test_unanswered_call_is_abandoned():
    record = CallRecord(uuid.uuid4().hex)
    record.start(CallWriter())
    await record.finish()
    assert (await CallRepo.get(record.call_id)).outcome == "abandoned"


async def test_database_rejects_double_booking():
    patients = await scheduler.find_patients_by_phone("4155550181")
    assert [p.first_name for p in patients] == ["Jordan"]
    start = datetime(2032, 3, 2, 9, 0)
    first = await scheduler.book(
        patient_id=patients[0].id, provider_id="dr-patel", starts_at=start,
        visit_type="follow_up", reason="x", session_id=None,
    )
    with pytest.raises(scheduler.SlotTaken):
        await scheduler.book(
            patient_id=patients[0].id, provider_id="dr-patel", starts_at=start,
            visit_type="follow_up", reason="y", session_id=None,
        )
    # Cancelled slots free up again (the unique index only covers booked rows).
    await scheduler.cancel(first.id)
    again = await scheduler.book(
        patient_id=patients[0].id, provider_id="dr-patel", starts_at=start,
        visit_type="follow_up", reason="z", session_id=None,
    )
    await scheduler.cancel(again.id)
    assert scheduler.normalize_phone("+1 (415) 555-0181") == "4155550181"
    assert scheduler.normalize_phone("555") is None
