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


@pytest.mark.parametrize("text", ["no", "No, that's all, thanks.", "नहीं जी।", "बस इतना ही।", "अलविदा!", "जी शुक्रिया।"])
def test_signoffs_end_a_call_only_after_a_farewell(text):
    assert tools.caller_is_done(text)
    assert tools.mutual_goodbye("धन्यवाद।", text)
    assert not tools.mutual_goodbye("धन्यवाद। कुछ और चाहिए?", text)
