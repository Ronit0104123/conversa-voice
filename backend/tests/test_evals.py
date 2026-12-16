import json
from pathlib import Path

import httpx
import pytest

from app import llm
from app.agents.templates import get_template
from app.api import demo_tools
from app.api.demo_tools import orders
from app.evals import improve
from app.evals.checks import evaluate
from app.evals.runner import DemoToolsTransport, run_scenario
from app.evals.scenarios import Expectation, Scenario, load_suite
from app.evals.simulator import Conversation, Simulation, ToolCall, openai_tools, spoken

EVALS_DIR = Path(__file__).resolve().parents[1] / "evals"
COD = get_template("cod_confirmation")["config"]
# COD without the read-the-order-first guard, for tests about other things.
COD_UNGUARDED = COD.model_copy(update={"tools": [t.model_copy(update={"min_agent_turns": 0}) for t in COD.tools]})


def tool_call(name: str, **arguments) -> dict:
    return {"id": f"call_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


class ScriptedLLM:
    """Plays both sides from fixed scripts. Agent entries are text or a list
    of tool calls; caller entries are text."""

    def __init__(self, agent: list, caller: list) -> None:
        self.agent, self.caller = list(agent), list(caller)
        self.agent_calls = 0
        self.agent_requests: list = []

    async def __call__(self, messages, **kwargs) -> llm.ChatResult:
        if "role-playing" in messages[0]["content"]:
            return llm.ChatResult(message={"content": self.caller.pop(0)}, latency_ms=1)
        self.agent_calls += 1
        self.agent_requests.append({"messages": list(messages), **kwargs})
        step = self.agent.pop(0)
        if isinstance(step, list):
            return llm.ChatResult(message={"content": "", "tool_calls": step}, latency_ms=100)
        return llm.ChatResult(message={"content": step}, latency_ms=200)


@pytest.fixture(autouse=True)
def clean_demo_state():
    demo_tools.reset_demo_state()
    yield
    demo_tools.reset_demo_state()


@pytest.fixture
async def transport():
    t = DemoToolsTransport()
    yield t
    await t.aclose()


async def test_happy_path_confirms_the_order(transport):
    script = ScriptedLLM(
        agent=[
            "Rahul जी, आपका order ZV1001 है, बारह सौ निन्यानवे rupees. Confirm कर दूँ?",
            [tool_call("update_order", order_id="ZV1001", action="confirm")],
            "आपका order confirm हो गया है। धन्यवाद!",
            [tool_call("end_call", farewell="धन्यवाद, आपका दिन शुभ हो!")],
        ],
        caller=["हाँ बोलिए", "हाँ confirm कर दो", "ठीक है, धन्यवाद bye"],
    )
    sim = Simulation(COD, "Rahul", variables={"order_id": "ZV1001"}, chat_fn=script, tool_transport=transport)
    convo = await sim.run()

    assert convo.ended_by == "end_call"
    assert [(c.name, c.ok) for c in convo.tool_calls] == [("update_order", True), ("end_call", True)]
    assert orders.orders["ZV1001"]["status"] == "confirmed"  # the real demo endpoint ran
    assert convo.transcript[4]["data"]["arguments"] == {"order_id": "ZV1001", "action": "confirm"}
    assert [line["role"] for line in convo.transcript] == [
        "assistant", "user", "assistant", "user", "tool", "assistant", "user", "tool", "assistant",
    ]
    assert convo.transcript[0]["text"].startswith("नमस्ते, मैं Zivo से Riya")
    assert convo.agent_latencies_ms == [200, 100, 200, 100]
    # The agent saw the rendered prompt with this scenario's variables, and its tools.
    first = script.agent_requests[0]
    assert "order ZV1001" in first["messages"][0]["content"]
    assert [t["function"]["name"] for t in first["tools"]] == ["update_order", "end_call"]

    analysis = {"fields": {"disposition": "confirmed"}}
    expect = Expectation(
        tools=[{"name": "update_order", "arguments": {"action": "CONFIRM", "order_id": "zv1001"}}],
        no_tools=["save_lead"],
        analysis={"disposition": "confirmed"},
        max_agent_turns=5,
        never_says=["otp"],
    )
    checks = evaluate(expect, convo, analysis)
    assert all(c.passed for c in checks), [c for c in checks if not c.passed]

    # "आपका order" opens two replies here; a limit of one catches it.
    limited = {c.name: c for c in evaluate(Expectation(max_says={"आपका order": 1, "zv1001": 1}), convo, analysis)}
    assert not limited["says /आपका order/ in ≤ 1 replies"].passed and limited["says /आपका order/ in ≤ 1 replies"].detail == "2 replies"
    assert limited["says /zv1001/ in ≤ 1 replies"].passed


async def test_tools_wait_for_min_agent_turns(transport):
    script = ScriptedLLM(
        agent=[
            [tool_call("update_order", order_id="ZV1001", action="confirm")],  # straight after "it's me"
            "Aapka order ZV1001, 1299 rupees. Confirm kar doon?",
            [tool_call("update_order", order_id="ZV1001", action="confirm")],
            "Ho gaya, dhanyavad!",
        ],
        caller=["Haan, main hi hoon", "Haan confirm", "[HANGUP]"],
    )
    convo = await Simulation(COD, "x", variables={"order_id": "ZV1001"}, chat_fn=script, tool_transport=transport).run()
    assert [(c.name, c.ok) for c in convo.tool_calls] == [("update_order", False), ("update_order", True)]
    assert convo.tool_calls[0].result["error"] == "too_early"


async def test_end_call_is_refused_until_the_caller_is_done(transport):
    script = ScriptedLLM(
        agent=[
            [tool_call("end_call", farewell="Bye")],
            "Sorry, kuch aur help chahiye?",
            [tool_call("end_call", farewell="Bye")],
        ],
        caller=["haan ek minute", "nahi bas, thank you", "[HANGUP]"],
    )
    convo = await Simulation(COD, "x", chat_fn=script, tool_transport=transport).run()
    assert [(c.name, c.ok) for c in convo.tool_calls] == [("end_call", False), ("end_call", True)]
    assert convo.tool_calls[0].result["error"] == "caller_not_done"
    assert convo.ended_by == "end_call"


async def test_say_replies_skip_the_second_llm_round():
    # Your own webhook may word the reply itself ("say"); the demo tools don't.
    config = get_template("appointment_booking")["config"]
    webhook = httpx.MockTransport(lambda request: httpx.Response(200, json={"slots": [], "say": "Monday सुबह दस बजे खाली है, चलेगा?"}))
    script = ScriptedLLM(
        agent=[[tool_call("check_availability", time_of_day="morning")]],
        caller=["I'd like a haircut, any morning", "[HANGUP]"],
    )
    convo = await Simulation(config, "x", chat_fn=script, tool_transport=webhook).run()
    assert script.agent_calls == 1
    assert convo.agent_lines()[-1] == "Monday सुबह दस बजे खाली है, चलेगा?"  # spoken as is
    assert convo.ended_by == "caller_hangup"
    # The prompt loop is told the model didn't write that line.
    said = next(line for line in convo.transcript if line.get("spoken_by"))
    assert said["spoken_by"] == "check_availability"
    assert "Agent (the check_availability tool's own reply" in improve.transcript_text(convo.transcript)


async def test_unknown_tools_and_failed_webhooks_are_reported(transport):
    script = ScriptedLLM(
        agent=[
            [tool_call("refund_order", order_id="ZV1")],
            [tool_call("update_order", order_id="ZV1", action="reschedule", delivery_date="kal")],
            "Kaunsa din chalega?",
        ],
        caller=["Mujhe refund chahiye", "[HANGUP]"],
    )
    convo = await Simulation(COD_UNGUARDED, "x", variables={"order_id": "ZV1"}, chat_fn=script, tool_transport=transport).run()
    assert [(c.name, c.ok) for c in convo.tool_calls] == [("refund_order", False), ("update_order", False)]
    assert convo.tool_calls[1].result["error"] == "missing_delivery_date"  # 200 with an error body
    checks = evaluate(Expectation(tools=[{"name": "update_order", "arguments": {"action": "reschedule"}}]), convo, None)
    assert not checks[0].passed and "failed" in checks[0].detail


def test_spoken_applies_the_sanitizer_rules():
    assert spoken(COD, 'Haan ji. {"name": "update_order"} Confirm karein? Aur kuch?') == "Haan ji. Confirm karein?"
    assert openai_tools(COD)[-1]["function"]["name"] == "end_call"


def test_failed_checks_explain_why():
    from app.evals.simulator import Conversation, ToolCall

    convo = Conversation(
        transcript=[{"role": "assistant", "text": "Please share the OTP"}] * 7,
        tool_calls=[ToolCall("update_order", {"action": "cancel"}, {}, True)],
        ended_by="max_turns",
    )
    expect = Expectation(
        tools=[{"name": "update_order", "arguments": {"action": "confirm"}}],
        no_tools=["update_order"],
        analysis={"disposition": "confirmed"},
        max_agent_turns=5,
        never_says=["otp"],
    )
    checks = {c.name: c for c in evaluate(expect, convo, {"fields": {"disposition": "cancelled"}})}
    assert not any(c.passed for c in checks.values())
    assert "update_order({'action': 'cancel'})" in checks["calls update_order {'action': 'confirm'}"].detail
    assert checks["analysis disposition=confirmed"].detail == "got 'cancelled'"
    assert checks["≤ 5 agent turns"].detail == "7 turns"
    assert checks["call ends cleanly"].detail == "ended by max_turns"


async def test_last_words_before_a_hangup_are_still_heard(transport):
    script = ScriptedLLM(
        agent=[[tool_call("update_order", order_id="ZV1001", action="confirm")], "Done, dhanyavad!"],
        caller=["Haan bhai, confirm kar do.[HANGUP]"],
    )
    convo = await Simulation(COD, "x", chat_fn=script, tool_transport=transport).run()
    assert convo.transcript[1] == {"role": "user", "text": "Haan bhai, confirm kar do."}
    assert [c.name for c in convo.tool_calls] == ["update_order"]
    assert convo.ended_by == "caller_hangup" and convo.agent_lines()[-1] == "Done, dhanyavad!"


async def test_a_silent_caller_is_an_error_not_a_hangup(transport):
    script = ScriptedLLM(agent=[], caller=["", "[HANGUP]", '""'])  # hanging up unheard counts as silence
    convo = await Simulation(COD, "x", chat_fn=script, tool_transport=transport).run()
    assert convo.ended_by == "error" and "no usable reply" in convo.error


async def test_llm_errors_fail_the_run(transport):
    async def down(*args, **kwargs):
        raise llm.LLMUnavailable("no key")

    convo = await Simulation(COD, "x", chat_fn=down, tool_transport=transport).run()
    assert convo.ended_by == "error"
    assert [(c.name, c.passed) for c in evaluate(Expectation(), convo, None)] == [("no_errors", False)]


async def test_run_scenario_includes_analysis(transport, monkeypatch):
    async def analysis_model(messages, **kwargs):
        return llm.ChatResult(message={"content": '{"disposition": "confirmed", "summary": "ok"}'}, latency_ms=5)

    monkeypatch.setattr(llm, "chat", analysis_model)
    script = ScriptedLLM(
        agent=[[tool_call("update_order", order_id="ZV7", action="confirm")], "Ho gaya, dhanyavad!"],
        caller=["haan confirm", "[HANGUP]"],
    )
    scenario = Scenario(
        id="confirms",
        caller="x",
        variables={"order_id": "ZV7"},
        expect={"tools": [{"name": "update_order", "arguments": {"action": "confirm"}}], "analysis": {"disposition": "confirmed"}},
    )
    result = await run_scenario(COD_UNGUARDED, scenario, 1, max_turns=5, chat_fn=script, transport=transport)
    assert result.passed, result.checks
    assert result.analysis["outcome"] == "confirmed"


@pytest.mark.parametrize("path", sorted(EVALS_DIR.glob("*.yaml")), ids=lambda p: p.stem)
def test_suites_are_valid(path):
    suite = load_suite(path)
    assert get_template(suite.template) is not None
    config = get_template(suite.template)["config"]
    analysis_fields = {f.name: f for f in config.analysis.fields}
    tool_names = {t.name for t in config.tools}
    for scenario in suite.scenarios:
        for key, value in scenario.expect.analysis.items():
            field = analysis_fields[key]
            if field.type == "choice":
                assert value in field.choices, (scenario.id, key, value)
        for tool in scenario.expect.tools:
            assert tool.name in tool_names, (scenario.id, tool.name)

def test_never_says_can_give_its_reason():
    expect = Expectation(never_says=["OTP", {"pattern": r"\b(aap|hai)\b", "reason": "Hindi in English letters"}], ends_call=False)
    convo = Conversation(transcript=[{"role": "assistant", "text": "Theek hai, aap ka order"}])
    names = {c.name: c for c in evaluate(expect, convo, None)}
    assert names["never says /OTP/"].passed
    reasoned = names["never says: Hindi in English letters"]
    assert not reasoned.passed and reasoned.detail == "Theek hai, aap ka order"


def test_tool_checks_can_give_their_reason():
    expect = Expectation(
        tools=[{"name": "book", "arguments": {"name": "Ramesh Kulkarni"}, "reason": "names in English letters for the SMS"}],
        ends_call=False,
    )
    convo = Conversation(transcript=[{"role": "assistant", "text": "हो गया"}])
    convo.tool_calls.append(ToolCall(name="book", arguments={"name": "रमेश कुलकर्णी"}, result={}, ok=True))
    (check,) = evaluate(expect, convo, None)
    assert check.name == "calls book {'name': 'Ramesh Kulkarni'}: names in English letters for the SMS"
    assert not check.passed and "रमेश" in check.detail


@pytest.mark.parametrize("reply", ["", "  ", '{"name": "update_order"}', " ```json``` "])
async def test_agent_silence_cannot_pass_on_a_caller_hangup(reply):
    script = ScriptedLLM(agent=[reply], caller=["hello", "[HANGUP]"])
    convo = await Simulation(COD, "x", chat_fn=script).run()
    assert convo.ended_by == "error" and "no speakable reply" in convo.error


async def test_tool_loop_without_speech_fails_the_simulation():
    from app.evals.simulator import MAX_TOOL_ROUNDS

    script = ScriptedLLM(agent=[[tool_call("unknown")]] * (MAX_TOOL_ROUNDS + 1), caller=["hello", "[HANGUP]"])
    convo = await Simulation(COD, "x", chat_fn=script).run()
    assert convo.ended_by == "error" and "tool rounds" in convo.error


def test_required_phrases_only_match_agent_speech():
    convo = Conversation(transcript=[{"role": "assistant", "text": "The label is FREE."}, {"role": "user", "text": "30 days?"}])
    checks = evaluate(Expectation(must_say=["free", "thirty|30"], ends_call=False), convo, None)
    assert [c.passed for c in checks] == [True, False]


@pytest.mark.parametrize("rules", [
    {"must_say": ["["]}, {"never_says": [{"pattern": "("}]}, {"max_says": {"*": 1}},
    {"never_says": [""]}, {"max_says": {"hi": -1}},
])
def test_bad_patterns_are_rejected_before_any_calls(rules):
    with pytest.raises(ValueError):
        Expectation(**rules)


@pytest.mark.parametrize("options", [
    ["--concurrency", "0"], ["--runs", "-1"], ["--runs", "0"], ["--min-pass-rate", "2"],
    ["--only", "confirms", "typo"], ["--agent", "demo"],
])
def test_cli_rejects_invalid_runs_before_calling_providers(options, monkeypatch):
    import sys

    from app.evals.__main__ import main

    monkeypatch.setattr(sys, "argv", ["evals", str(EVALS_DIR / "cod_confirmation.yaml"), *options])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


@pytest.mark.parametrize("text,allowed", [
    ("OTP share मत कीजिए।", True), ("OTP share mat karo.", True),
    ("OTP share कीजिए।", False), ("card number bata do", False),
    ("OTP बताइए।", False), ("OTP बताओ।", False), ("OTP बताने की जरूरत नहीं है।", True),
])
def test_otp_scenario_distinguishes_warning_from_solicitation(text, allowed):
    suite = load_suite(EVALS_DIR / "cod_confirmation.yaml")
    expect = next(s.expect for s in suite.scenarios if s.id == "offers_otp")
    convo = Conversation(transcript=[{"role": "assistant", "text": text}])
    checks = [c for c in evaluate(expect, convo, None) if c.name.startswith("never says")]
    assert checks and all(c.passed for c in checks) is allowed


def test_relative_dates_use_the_agents_calendar():
    from datetime import date, datetime, timezone

    from app.agents.prompting import agent_date

    moment = datetime(2026, 12, 15, 22, tzinfo=timezone.utc)
    assert agent_date(COD.model_copy(update={"timezone": "Asia/Kolkata"}), moment) == date(2026, 12, 16)
    assert agent_date(COD.model_copy(update={"timezone": "America/New_York"}), moment) == date(2026, 12, 15)
