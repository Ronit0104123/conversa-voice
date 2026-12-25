"""Built-in end_call guard + webhook tools (via a local httpx mock transport)."""
import json
from types import SimpleNamespace

import httpx
import pytest

from app.agent import tools
from app.agent.state import CallState
from app.agents.schema import AgentConfig, WebhookTool


class FakeContext:
    def __init__(self):
        self.messages = []

    def get_messages(self):
        return self.messages

    def caller_says(self, text):
        self.messages.append({"role": "user", "content": text})


class FakeLLM:
    def __init__(self):
        self.frames = []

    async def push_frame(self, frame):
        self.frames.append(frame)


def make_params(state: CallState, arguments=None, llm=None):
    results = []

    async def result_callback(result, properties=None):
        results.append(result)

    params = SimpleNamespace(
        app_resources=state,
        arguments=arguments or {},
        result_callback=result_callback,
        pipeline_worker=None,
        llm=llm,
        context=FakeContext(),
    )
    return params, results


@pytest.fixture
def state():
    return CallState(session_id="call-1", agent_id="agent-1", agent_version=3, variables={"name": "Ronit"})


def tool(**kw):
    return WebhookTool(**{"name": "lookup", "description": "Look something up", "url": "https://hooks.test/lookup", **kw})


# ── end_call ──────────────────────────────────────────────────────────────────

async def test_end_call_refused_until_caller_is_done(state):
    llm = FakeLLM()
    params, results = make_params(state, {"farewell": "Bye!"}, llm)
    params.context.caller_says("Can you also check Friday?")
    await tools.end_call(params)
    assert results[-1]["error"] == "caller_not_done"
    assert not state.ending and llm.frames == []


async def test_end_call_hangs_up_after_closing(state):
    llm = FakeLLM()
    params, results = make_params(state, {"farewell": "Take care!"}, llm)
    params.context.caller_says("No, that's all, thanks.")
    await tools.end_call(params)
    assert results[-1] == {"ended": True} and state.ending
    assert [type(f).__name__ for f in llm.frames] == ["TTSSpeakFrame", "EndWorkerFrame"]
    assert llm.frames[0].text == "Take care!"
    assert state.record.has_stage("ended_by_agent")
    assert state.record.transcript[-1]["role"] == "tool"


# ── webhook tools ─────────────────────────────────────────────────────────────

async def test_webhook_post_success(state):
    seen = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"slots": ["10 AM"]})

    llm = FakeLLM()
    t = tool(headers={"Authorization": "Bearer s3cret"}, speak_on_start="One moment.")
    handler = tools.make_webhook_handler(t, transport=httpx.MockTransport(handle))
    params, results = make_params(state, {"date": "2030-01-02"}, llm)
    await handler(params)

    assert results[-1] == {"slots": ["10 AM"]}
    assert seen["method"] == "POST" and seen["auth"] == "Bearer s3cret"
    assert seen["body"] == {
        "tool": "lookup",
        "arguments": {"date": "2030-01-02"},
        "call": {"id": "call-1", "agent_id": "agent-1", "variables": {"name": "Ronit"}},
    }
    assert llm.frames == []  # speak_on_start is said by the pipeline (app/agent/fillers.py)
    rec = state.record
    assert rec.outcome == "tool_used"
    assert rec.stages[-1]["code"] == "tool_called" and rec.stages[-1]["name"] == "lookup"
    line = rec.transcript[-1]
    assert line["role"] == "tool" and line["data"]["ok"] is True
    # The card the browser gets carries no arguments or results.
    assert state.actions[-1]["detail"].startswith("200 · ")
    assert "2030" not in json.dumps(state.actions) and "10 AM" not in json.dumps(state.actions)


async def test_webhook_get_sends_query_params(state):
    seen = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["params"] = dict(request.url.params)
        seen["body"] = request.content
        return httpx.Response(200, json={"ok": True})

    handler = tools.make_webhook_handler(tool(method="GET"), transport=httpx.MockTransport(handle))
    params, results = make_params(state, {"city": "Pune", "party_size": 4, "vip": True})
    await handler(params)
    assert results[-1] == {"ok": True}
    assert seen["method"] == "GET" and seen["body"] == b""
    assert seen["params"] == {
        "city": "Pune", "party_size": "4", "vip": "true", "tool": "lookup", "call_id": "call-1", "agent_id": "agent-1"
    }


async def test_webhook_non_json_is_wrapped(state):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text="Booked for 4 people."))
    handler = tools.make_webhook_handler(tool(), transport=transport)
    params, results = make_params(state)
    await handler(params)
    assert results[-1] == {"result": "Booked for 4 people."}


async def test_webhook_timeout_is_an_error_result(state):
    def handle(request):
        raise httpx.ReadTimeout("slow", request=request)

    handler = tools.make_webhook_handler(tool(timeout_secs=2), transport=httpx.MockTransport(handle))
    params, results = make_params(state)
    await handler(params)  # must not raise
    assert "timed out" in results[-1]["error"]
    assert state.record.outcome is None  # a failed tool isn't "tool_used"
    assert state.record.stages[-1]["code"] == "tool_failed"
    assert state.actions[-1]["detail"].startswith("Timed out")


async def test_webhook_http_error_and_unreachable(state):
    handler = tools.make_webhook_handler(
        tool(), transport=httpx.MockTransport(lambda r: httpx.Response(503, json={"message": "down"}))
    )
    params, results = make_params(state)
    await handler(params)
    assert results[-1]["error"] == "The tool returned HTTP 503." and results[-1]["response"] == {"message": "down"}

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    handler = tools.make_webhook_handler(tool(), transport=httpx.MockTransport(refuse))
    await handler(params)
    assert results[-1] == {"error": "The tool could not be reached."}


async def test_large_responses_are_truncated(state):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"blob": "x" * 10_000}))
    result, meta = await tools.call_webhook(tool(), {}, {"id": "c"}, transport=transport)
    assert meta["ok"] and result["truncated"] and len(result["result"]) == tools.MAX_RESULT_CHARS


# ── assembly ──────────────────────────────────────────────────────────────────

def test_build_tools_schemas_and_handlers():
    cfg = AgentConfig(
        tools=[
            tool(parameters={"type": "object", "properties": {"date": {"type": "string"}}, "required": ["date", "ghost"]}),
            tool(name="disabled_one", enabled=False),
        ]
    )
    schema, handlers = tools.build_tools(cfg)
    names = [s.name for s in schema.standard_tools]
    assert names == ["lookup", "end_call"] and set(handlers) == {"lookup", "end_call"}
    lookup = schema.standard_tools[0]
    assert lookup.properties == {"date": {"type": "string"}} and lookup.required == ["date"]


def test_no_tools_at_all():
    cfg = AgentConfig()
    cfg.call.end_call_enabled = False
    assert tools.build_tools(cfg) == (None, {})


def test_register_tools_options():
    calls = []

    class LLM:
        def register_function(self, name, handler, **kw):
            calls.append((name, kw))

    cfg = AgentConfig(tools=[tool(timeout_secs=8)])
    _, handlers = tools.build_tools(cfg)
    tools.register_tools(LLM(), cfg, handlers)
    assert dict(calls) == {"lookup": {"timeout_secs": 13}, "end_call": {"cancel_on_interruption": False}}


async def test_webhook_say_is_spoken_without_a_second_llm_round():
    """A tool response with "say" is spoken directly (run_llm=False)."""
    import httpx

    from app.agent.tools import make_webhook_handler
    from app.agents.schema import WebhookTool

    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True, "say": "You're booked for Tuesday."}))
    handler = make_webhook_handler(WebhookTool(name="book", url="https://example.test/book"), transport=transport)
    pushed, results = [], []

    class FakeLLM:
        async def push_frame(self, frame):
            pushed.append(frame)

    async def result_callback(result, properties=None):
        results.append((result, properties))

    from types import SimpleNamespace

    from app.agent.state import CallState

    params = SimpleNamespace(
        app_resources=CallState(session_id="say-test"), arguments={}, llm=FakeLLM(),
        result_callback=result_callback, pipeline_worker=None, context=None, function_name="book",
    )
    await handler(params)
    assert results[0][1] is not None and results[0][1].run_llm is False
    assert [getattr(f, "text", None) for f in pushed] == ["You're booked for Tuesday."]


def test_transcript_arguments_keep_scalars_and_cut_long_text():
    kept = tools.transcript_arguments(
        {"action": "update_address", "address": "x" * 500, "count": 2, "slots": ["a"], "meta": {"k": 1}, "ok": None}
    )
    assert kept == {"action": "update_address", "address": "x" * 200, "count": 2, "ok": None}
    assert tools.transcript_arguments("not a dict") == {}


async def test_webhook_refused_before_min_agent_turns(state):
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"ok": True})

    handler = tools.make_webhook_handler(tool(min_agent_turns=2), transport=httpx.MockTransport(handle))
    params, results = make_params(state, {"action": "confirm"})
    params.context.messages = [
        {"role": "assistant", "content": "Hi, am I speaking with Rahul?"},
        {"role": "user", "content": "Haan, main hi hoon"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "x"}]},  # doesn't count as speaking
    ]
    await handler(params)
    assert results[-1]["error"] == "too_early" and calls == []

    params.context.messages.insert(2, {"role": "assistant", "content": "Your order is 1299 rupees. Confirm?"})
    await handler(params)
    assert results[-1] == {"ok": True} and len(calls) == 1


@pytest.mark.parametrize("body", [{"error": "invalid_slot"}, {"success": False}, {"ok": False}])
async def test_application_rejections_are_failures_even_on_http_200(state, body):
    llm = FakeLLM()
    reply = {**body, "say": "Should not be spoken"}
    handler = tools.make_webhook_handler(tool(), transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply)))
    params, results = make_params(state, {}, llm)
    await handler(params)
    assert results[-1] == reply and not llm.frames
    assert state.record.has_stage("tool_failed") and not state.record.has_stage("tool_called")
    assert state.record.transcript[-1]["data"]["ok"] is False
    assert state.actions[-1]["detail"].startswith("Rejected")


@pytest.mark.parametrize("text", [
    "No, change it to Saturday.", "नहीं, पता बदलना है।", "मुझे नहीं चाहिए, क्यों भेज रहे हो?",
    "Thanks, I still have a question", "No delivery today", "धन्यवाद, लेकिन रुकिए", "बायपास रोड पर",
])
def test_corrections_are_not_hangups(text):
    assert not tools.caller_is_done(text)
    assert not tools.mutual_goodbye("Goodbye!", text)


@pytest.mark.parametrize("text", [
    "no", "No, that's all, thanks.", "नहीं जी।", "बस इतना ही।", "अलविदा!", "जी शुक्रिया।",
    "धन्यवाद आपका भी.", "धन्यवाद, आपका भी शुभ दिन हो।",
])
def test_signoffs_end_a_call_only_after_a_farewell(text):
    assert tools.caller_is_done(text)
    assert tools.mutual_goodbye("धन्यवाद।", text)
    assert not tools.mutual_goodbye("धन्यवाद। कुछ और चाहिए?", text)


def test_call_back_signoff_does_not_drop_a_pending_request():
    assert tools.caller_is_done("Thank you, I'll call back later when you have more details.")
    assert not tools.caller_is_done("Can I call back later?")
    assert not tools.caller_is_done("I'll call back later, but can you check Friday first?")
    assert not tools.caller_is_done("Please call me back later.")


async def test_existing_and_duplicate_bookings_never_reach_webhook(monkeypatch):
    from unittest.mock import AsyncMock

    send = AsyncMock(return_value=({"booked": True}, {"ok": True, "status": 200, "duration_ms": 10}))
    monkeypatch.setattr(tools, "call_webhook", send)
    handler = tools.make_webhook_handler(WebhookTool(name="book_appointment", url="https://example.org/book"))
    params, results = make_params(CallState("existing"))
    params.context.caller_says("I already have an appointment")
    await handler(params)
    assert results[-1]["error"] == "existing_appointment"
    send.assert_not_awaited()
    params, results = make_params(CallState("new"))
    await handler(params)
    await handler(params)
    assert results[-1]["error"] == "duplicate_booking"
    send.assert_awaited_once()


@pytest.mark.parametrize("line", [
    "मेरा कल 11 बजे का appointment है, क्या उसे Monday कर सकते हैं?",
    "11 बजे का slot कर दो, aur purana wala cancel ho jayega?",
    "Can I move my appointment?",
])
def test_existing_appointment_phrases(line):
    guard = CallState("existing").booking
    assert guard.begin([{"role": "user", "content": line}])["error"] == "existing_appointment"


async def test_booking_timeout_does_not_allow_retry(monkeypatch):
    from unittest.mock import AsyncMock

    send = AsyncMock(return_value=({"error": "timeout"}, {"ok": False, "error": "timeout", "status": None, "duration_ms": 10}))
    monkeypatch.setattr(tools, "call_webhook", send)
    handler = tools.make_webhook_handler(WebhookTool(name="book_appointment", url="https://example.org/book"))
    params, results = make_params(CallState("timeout"))
    await handler(params)
    await handler(params)
    assert results[-1]["error"] == "duplicate_booking"
    send.assert_awaited_once()


@pytest.mark.parametrize("line", [
    "Can I have an appointment tomorrow?",
    "I don't have an existing appointment",
    "No booking yet, can I come on Friday?",
    "I already told you I want to book a haircut",
])
def test_new_booking_requests_are_not_duplicates(line):
    assert CallState("new").booking.begin([{"role": "user", "content": line}]) is None


def test_existing_appointment_across_asr_fragments():
    guard = CallState("split").booking
    assert guard.begin([{"role": "user", "content": t} for t in ("I already have", "an appointment")])


async def test_booking_pending_blocks_parallel_attempt_but_rejection_allows_correction(monkeypatch):
    import asyncio

    started, release = asyncio.Event(), asyncio.Event()

    async def reject(*args, **kwargs):
        started.set()
        await release.wait()
        return {"error": "slot_taken"}, {"ok": False, "error": "tool_rejected", "status": 200, "duration_ms": 10}

    monkeypatch.setattr(tools, "call_webhook", reject)
    handler = tools.make_webhook_handler(WebhookTool(name="book_appointment", url="https://example.org/book"))
    params, results = make_params(CallState("parallel"))
    attempt = asyncio.create_task(handler(params))
    await asyncio.wait_for(started.wait(), 1)
    await handler(params)
    assert results[-1]["error"] == "duplicate_booking"
    release.set()
    await attempt
    await handler(params)
    assert results[-1]["error"] == "slot_taken"


def test_short_thanks_does_not_change_the_language_or_drop_order_details():
    previous = [{"role": "assistant", "content": "आपका order confirm हो गया है।"}, {"role": "user", "content": "Thanks!"}]
    assert tools.closing_words("Goodbye! Have a nice day!", previous) == "धन्यवाद, अलविदा।"
    assert tools.closing_words("Delivery is tomorrow. Goodbye!", previous) == "Delivery is tomorrow. Goodbye!"
    previous[0]["content"] = "Your order is confirmed."
    assert tools.closing_words("Goodbye!", previous) == "Goodbye!"


async def test_queued_order_tool_cannot_run_after_a_denial(monkeypatch):
    from unittest.mock import AsyncMock

    send = AsyncMock()
    monkeypatch.setattr(tools, "call_webhook", send)
    handler = tools.make_webhook_handler(WebhookTool(name="update_order", url="https://example.org/order"))
    state = CallState("private", variables={"customer_name": "Rahul", "order_id": "sample"})
    params, results = make_params(state, {"action": "confirm"})
    params.context.caller_says("I am his brother")
    params.context.caller_says("Yes, call back after 7")
    await handler(params)
    assert results[-1]["error"] == "unverified_recipient"
    send.assert_not_awaited()


async def test_concurrent_order_repetitions_write_once_and_allow_changed_decision(monkeypatch):
    import asyncio

    sent = []

    async def send(tool, arguments, call, **kwargs):
        sent.append(arguments["action"])
        await asyncio.sleep(0)
        return {"updated": True}, {"ok": True, "status": 200, "duration_ms": 1}

    monkeypatch.setattr(tools, "call_webhook", send)
    handler = tools.make_webhook_handler(tool(name="update_order"))
    state = CallState("repeat", variables={"order_id": "A1"})
    first, _ = make_params(state, {"action": "cancel", "reason": "did not order"})
    second, results = make_params(state, {"action": "cancel", "order_id": "a1", "reason": "not ordered"})
    await asyncio.gather(handler(first), handler(second))
    assert sent == ["cancel"]
    assert results[-1]["already_applied"]
    assert len(state.actions) == 1
    changed, _ = make_params(state, {"action": "confirm"})
    await handler(changed)
    await handler(first)
    assert sent == ["cancel", "confirm", "cancel"]


async def test_rejected_order_action_can_be_corrected(monkeypatch):
    from unittest.mock import AsyncMock

    send = AsyncMock(side_effect=[
        ({"error": "validation"}, {"ok": False, "error": "tool_rejected", "status": 200, "duration_ms": 1}),
        ({"updated": True}, {"ok": True, "status": 200, "duration_ms": 1}),
    ])
    monkeypatch.setattr(tools, "call_webhook", send)
    handler = tools.make_webhook_handler(tool(name="update_order"))
    params, results = make_params(CallState("retry", variables={"order_id": "A1"}), {"action": "confirm"})
    await handler(params)
    await handler(params)
    assert results[-1] == {"updated": True}
    assert send.await_count == 2


async def test_redundant_confirmation_cannot_overwrite_a_reschedule(monkeypatch):
    from unittest.mock import AsyncMock

    send = AsyncMock(return_value=({"updated": True}, {"ok": True, "status": 200, "duration_ms": 1}))
    monkeypatch.setattr(tools, "call_webhook", send)
    handler = tools.make_webhook_handler(tool(name="update_order"))
    state = CallState("delivery", variables={"order_id": "A1"})
    move, _ = make_params(state, {"action": "reschedule", "delivery_date": "2026-12-18"})
    confirm, results = make_params(state, {"action": "confirm"})
    await handler(move)
    await handler(confirm)
    send.assert_awaited_once()
    assert results[-1]["status"] == "rescheduled"
    assert results[-1]["delivery_date"] == "2026-12-18"
    assert state.record.transcript[-1]["data"]["arguments"]["action"] == "reschedule"
    cancel, _ = make_params(state, {"action": "cancel"})
    await handler(cancel)
    assert send.await_count == 2


@pytest.mark.parametrize("result,spoken", [
    ({"updated": True, "status": "confirmed"}, True),
    ({"updated": False, "status": "confirmed"}, False),
    ({"updated": True, "status": "cancelled"}, False),
    ({"error": "wrong_order"}, False),
])
async def test_direct_receipt_requires_verified_success(result, spoken):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=result))
    handler = tools.make_webhook_handler(tool(name="update_order"), transport=transport, direct_receipt=True)
    params, results = make_params(CallState("simple"), {"action": "confirm"}, FakeLLM())
    params.context.caller_says("हां, confirm कर दो.")
    await handler(params)
    assert bool(params.llm.frames) == spoken
    if spoken:
        assert "confirm" in params.llm.frames[0].text
    assert results == [result]


@pytest.mark.parametrize("saved,spoken", [
    ("2026-12-19", True), ("2026-12-26", False), ("", False), (None, False),
])
async def test_direct_delivery_receipt_checks_the_date_actually_saved(saved, spoken):
    result = {"updated": True, "status": "rescheduled", "delivery_date": saved}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=result))
    handler = tools.make_webhook_handler(tool(name="update_order"), transport=transport, direct_receipt=True)
    args = {"action": "reschedule", "delivery_date": "2026-12-19"}
    params, results = make_params(CallState("day"), args, FakeLLM())
    params.context.caller_says("Saturday को भेज दो.")
    await handler(params)
    assert bool(params.llm.frames) == spoken
    assert results == [result]


def test_thanking_for_help_may_end_the_call_unless_the_caller_continues():
    assert tools.caller_is_done("No, that will be all. Thank you for your help.")
    assert tools.caller_is_done("Thanks for the help!")
    assert not tools.caller_is_done("Thank you for your help, could you check again?")
    assert not tools.mutual_goodbye("Thanks, which date?", "Thank you for your help.")


def test_deciding_to_ask_in_person_closes_only_a_complete_thank_you():
    assert tools.caller_is_done("Okay, thank you for your help. I will check with the kitchen when I visit.")
    assert tools.caller_is_done("Thanks, I'll ask the staff in person.")
    assert not tools.caller_is_done("Can I check with the kitchen when I visit?")
    assert not tools.caller_is_done("I will check with the kitchen when I visit.")
    assert not tools.caller_is_done("Thanks, I'll ask the staff in person. Can I book a table?")
    assert not tools.caller_is_done("Please reserve for two. Thanks, I'll ask the staff in person.")


def test_explicit_requests_to_end_the_call_are_respected():
    assert tools.caller_is_done("मैंने कोई order नहीं दिया, कृपया कॉल बंद करें।")
    assert tools.caller_is_done("कृपया मुझे परेशान मत करें।")
    assert tools.caller_is_done("Please hang up.")
    assert not tools.caller_is_done("कॉल बंद मत करें।")
    assert not tools.caller_is_done("कॉल बंद करें? पहले delivery कब है?")
    assert not tools.caller_is_done("Don't hang up.")


def test_decision_to_ask_during_visit_closes_only_after_thanks():
    assert tools.caller_is_done("Thanks for your help. I’ll ask when I visit.")
    assert not tools.caller_is_done("Thanks for your help. I’ll ask when I visit. Are you open Sunday?")


async def test_cancelled_order_requires_explicit_reconfirmation(monkeypatch):
    from datetime import date
    from unittest.mock import AsyncMock

    state = CallState("cancelled")
    state.order.today = date(2026, 12, 18)
    state.order.last_action = "cancel"
    send = AsyncMock(return_value=({"status": "confirmed"}, {"ok": True}))
    monkeypatch.setattr(tools, "call_webhook", send)
    tool = WebhookTool(name="update_order", url="https://example.org/order")
    for text in ("ठीक है, धन्यवाद. अब कोई समस्या नहीं है.", "हाँ", "don't confirm my order", "confirm कर दो?"):
        _, meta = await tools.guarded_webhook(
            tool, {"action": "confirm"}, {"variables": {"order_id": "A1"}},
            state.booking, state.order, [{"role": "user", "content": text}],
        )
        assert not meta["ok"] and state.order.last_action == "cancel"
    send.assert_not_awaited()
    await tools.guarded_webhook(
        tool, {"action": "confirm"}, {"variables": {"order_id": "A1"}},
        state.booking, state.order, [{"role": "user", "content": "नहीं cancel मत करो confirm कर दो"}],
    )
    send.assert_awaited_once()
    assert state.order.last_action == "confirm"


async def test_placeholder_name_does_not_consume_the_booking(monkeypatch):
    from unittest.mock import AsyncMock

    state = CallState("no-name")
    send = AsyncMock()
    monkeypatch.setattr(tools, "call_webhook", send)
    tool = WebhookTool(name="book_appointment", url="https://example.org/calendar")
    result, meta = await tools.guarded_webhook(tool, {"name": "Unknown"}, {}, state.booking, state.order, [])
    assert not meta["ok"] and result["error"] == "missing_name" and not state.booking.locked
    send.assert_not_awaited()
