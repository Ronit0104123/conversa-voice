import pytest
from pydantic import ValidationError

from app import llm
from app.agents.schema import AgentConfig, AnalysisConfig, AnalysisField
from app.agents.templates import get_template
from app.analysis import extractor
from app.analysis.extractor import analyze_call, build_messages, coerce, format_transcript, parse_result

COD = get_template("cod_confirmation")["config"]

TRANSCRIPT = [
    {"role": "assistant", "text": "नमस्ते, क्या मेरी बात Rahul जी से हो रही है?"},
    {"role": "user", "text": "हाँ बोलिए"},
    {"role": "assistant", "text": "आपका order confirm कर दूँ?", "interrupted": True},
    {"role": "user", "text": "Saturday ko bhej do"},
    {"role": "tool", "text": "update_order", "data": {"ok": True, "arguments": {"action": "reschedule", "delivery_date": "2026-12-12"}}},
    {"role": "tool", "text": "update_order", "data": {"ok": False, "error": "timeout"}},
    {"role": "assistant", "text": ""},
]


def test_analysis_config_validation():
    with pytest.raises(ValidationError, match="no choices"):
        AnalysisField(name="x", type="choice")
    with pytest.raises(ValidationError):
        AnalysisField(name="bad name")
    with pytest.raises(ValidationError, match="unique"):
        AnalysisConfig(fields=[AnalysisField(name="a"), AnalysisField(name="a")])
    with pytest.raises(ValidationError, match="outcome_field"):
        AnalysisConfig(fields=[AnalysisField(name="a")], outcome_field="b")
    assert AgentConfig().analysis.enabled is False


def test_format_transcript():
    text = format_transcript(TRANSCRIPT)
    assert text.splitlines() == [
        "Agent: नमस्ते, क्या मेरी बात Rahul जी से हो रही है?",
        "Caller: हाँ बोलिए",
        "Agent: आपका order confirm कर दूँ? [interrupted]",
        "Caller: Saturday ko bhej do",
        "[tool update_order(action=reschedule, delivery_date=2026-12-12): ok]",
        "[tool update_order: failed (timeout)]",
    ]


def test_format_transcript_keeps_the_end_of_long_calls(monkeypatch):
    monkeypatch.setattr(extractor, "_MAX_TRANSCRIPT_CHARS", 40)
    lines = [{"role": "user", "text": f"line {i}"} for i in range(20)]
    text = format_transcript(lines)
    assert text.startswith("…") and text.endswith("Caller: line 19")


def test_build_messages_describes_every_field():
    system, user = build_messages(COD.analysis, "Agent: hi", {"order_id": "ZV1", "today": "x"})
    assert '"disposition" (one of "confirmed", "cancelled"' in system["content"]
    assert '"needs_human" (true, false or null)' in system["content"]
    assert '"summary" (string)' in system["content"]
    assert "order_id: ZV1" in user["content"] and "today" not in user["content"]


def test_coerce():
    choice = AnalysisField(name="d", type="choice", choices=["confirmed", "cancelled"])
    assert coerce(choice, "Confirmed") == "confirmed"
    assert coerce(choice, "maybe") is None
    flag = AnalysisField(name="f", type="boolean")
    assert [coerce(flag, v) for v in (True, "yes", "No", "haan", "unclear", None)] == [True, True, False, True, None, None]
    number = AnalysisField(name="n", type="number")
    assert [coerce(number, v) for v in ("1,299", 12, "4.5", "lots", True)] == [1299, 12, 4.5, None, None]
    text = AnalysisField(name="t")
    assert [coerce(text, v) for v in ("  hi ", "null", "", "N/A", 5)] == ["hi", None, None, None, "5"]


def test_parse_result_tolerates_messy_model_output():
    raw = 'Sure! ```json\n{"disposition": "Rescheduled", "new_delivery_date": "2026-12-12", "invented": 1, "summary": "Moved to Saturday."}\n```'
    result = parse_result(COD.analysis, raw)
    assert result["outcome"] == "rescheduled"
    assert result["fields"]["disposition"] == "rescheduled"
    assert result["fields"]["new_delivery_date"] == "2026-12-12"
    assert result["fields"]["cancel_reason"] is None
    assert "invented" not in result["fields"]
    assert result["summary"] == "Moved to Saturday."

    empty = parse_result(COD.analysis, "I can't help with that.")
    assert empty["outcome"] is None and all(v is None for v in empty["fields"].values())


def _fake_chat(reply: str, seen: dict):
    async def chat(messages, **kwargs):
        seen.update(kwargs, messages=messages)
        return llm.ChatResult(message={"content": reply}, latency_ms=12.5)

    return chat


async def test_analyze_call(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(llm, "chat", _fake_chat('{"disposition": "confirmed", "language": "hinglish", "summary": "Confirmed."}', seen))
    result = await analyze_call(COD, TRANSCRIPT, {"order_id": "ZV1"})
    assert result["outcome"] == result["fields"]["disposition"] == "rescheduled"
    assert result["fields"]["new_delivery_date"] == "2026-12-12"
    assert result["fields"]["language"] == "hinglish"
    assert result["model"] == "openai:gpt-4.1-mini" and result["latency_ms"] == 12.5
    assert seen["json_mode"] is True and seen["temperature"] == 0


async def test_analyze_call_skips_when_there_is_nothing_to_do(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(llm, "chat", _fake_chat("{}", seen))
    assert await analyze_call(AgentConfig(), TRANSCRIPT) is None  # analysis off
    assert await analyze_call(COD, [{"role": "assistant", "text": "Hello?"}]) is None  # nobody spoke
    assert seen == {}


async def test_analyze_call_survives_model_failure(monkeypatch):
    async def down(*args, **kwargs):
        raise llm.LLMUnavailable("ollama returned HTTP 503")

    monkeypatch.setattr(llm, "chat", down)
    assert await analyze_call(COD, TRANSCRIPT[:4]) is None
    result = await analyze_call(COD, TRANSCRIPT)
    assert result["outcome"] == "rescheduled"
    assert result["fields"]["new_delivery_date"] == "2026-12-12"
    assert "model" not in result and result["summary"] is None


async def test_last_success_wins_over_a_failed_retry(monkeypatch):
    monkeypatch.setattr(llm, "chat", _fake_chat('{"disposition":"confirmed"}', {}))
    def action(name, ok):
        return {"role": "tool", "text": "update_order", "data": {
            "tool": "update_order", "ok": ok, "arguments": {"action": name},
        }}
    result = await analyze_call(COD, [*TRANSCRIPT, action("cancel", True), action("confirm", False)])
    assert result["outcome"] == result["fields"]["disposition"] == "cancelled"
