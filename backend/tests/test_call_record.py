"""The call report: one `calls` row per call, saved in the background."""
import uuid

import pytest

from app.core.call_record import CallRecord
from app.core.store import CallRepo, init_db
from app.core.writer import CallWriter

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
async def db():
    await init_db()


async def test_call_record_round_trip():
    call_id = uuid.uuid4().hex
    record = CallRecord(
        call_id, channel="phone", caller_number="+14155550181", stack={"llm": "mock"},
        agent_id="agent-1", agent_version=4, agent_name="Support bot",
    )
    record.start(CallWriter())
    record.mark_stage("connected")
    record.add_line("assistant", "Hi, this is Ava.")
    record.add_line("user", "Can you check my order?")
    record.mark_stage("tool_called", name="check_order")
    record.mark_stage("tool_called", name="check_order")  # exact repeat ignored
    record.mark_stage("tool_called", name="refund")  # same code, different tool kept
    record.set_outcome("completed")
    record.set_outcome("tool_used")  # stronger outcome wins
    record.set_outcome("idle_timeout")
    record.set_outcome("not-an-outcome")
    record.add_latency(900)
    record.add_latency(1100)
    record.add_stage_latency("llm_ttfb", 400)
    record.add_usage(tts_characters=120, cost_usd=0.001)
    await record.finish()

    row = await CallRepo.get(call_id)
    assert row.outcome == "tool_used"
    assert row.agent_id == "agent-1" and row.agent_version == 4
    assert row.channel == "phone" and row.turn_count == 1
    assert [s["code"] for s in row.stages] == ["connected", "tool_called", "tool_called", "ended"]
    assert [line["role"] for line in row.transcript] == ["assistant", "user"]
    assert row.metrics["p50_ms"] == 1000 and row.metrics["stages"]["llm_ttfb"] == 400
    assert row.usage["tts_characters"] == 120
    assert row.duration_secs is not None and row.ended_at is not None


async def test_unanswered_call_is_abandoned():
    record = CallRecord(uuid.uuid4().hex)
    record.start(CallWriter())
    await record.finish()
    assert (await CallRepo.get(record.call_id)).outcome == "abandoned"


async def test_answered_call_defaults_to_completed():
    record = CallRecord(uuid.uuid4().hex)
    record.start(CallWriter())
    record.add_line("user", "Hello?")
    await record.finish()
    assert (await CallRepo.get(record.call_id)).outcome == "completed"


async def test_end_reasons_beat_default_outcomes():
    record = CallRecord(uuid.uuid4().hex)
    record.add_line("user", "Hello?")
    record.set_outcome("time_limit")
    await record.finish()
    assert record.outcome == "time_limit"
    record = CallRecord(uuid.uuid4().hex)
    record.set_outcome("tool_used")
    record.set_outcome("error")
    record.set_outcome("transferred")
    assert record.outcome == "transferred"


async def test_summary_and_webhook_payload():
    record = CallRecord("c1", agent_id="a1", agent_version=2, agent_name="Demo", stack={"llm": "ollama"})
    record.add_line("user", "Hi")
    record.add_latency(800)
    record.add_usage(cost_usd=0.0123)
    await record.finish()
    summary = record.summary()
    assert summary["id"] == "c1" and summary["agent_name"] == "Demo" and summary["agent_version"] == 2
    assert summary["outcome"] == "completed" and summary["stages"] == ["ended"]
    assert summary["latency_p50_ms"] == 800 and summary["estimated_cost_usd"] == 0.0123
    assert summary["ended_at"] and summary["duration_secs"] is not None

    payload = record.webhook_payload({"name": "Ronit"})
    assert payload["event"] == "call.ended" and payload["call"] == summary
    assert payload["transcript"][0]["text"] == "Hi" and payload["variables"] == {"name": "Ronit"}
    assert set(payload) == {"event", "call", "transcript", "stages", "metrics", "usage", "variables", "analysis", "flags"}
    assert payload["flags"] == [] and summary["flag_count"] == 0
    assert payload["analysis"] is None and summary["analysis_outcome"] is None


def test_turn_breakdowns_are_kept_in_order():
    from app.core.call_record import CallRecord

    record = CallRecord("c1", agent_id="a", channel="web")
    record.add_turn_breakdown(1834.56, {"endpointing_wait": 200.0, "transcription": 346.04, "llm_inference": 780.2})
    record.add_turn_breakdown(950.0, {"llm_inference": 600.0})
    out = record.metrics()["turn_breakdowns"]
    assert [b["total_ms"] for b in out] == [1834.6, 950.0]
    assert out[0]["parts"]["transcription"] == 346.0
