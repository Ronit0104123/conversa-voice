from pipecat.frames.frames import (
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSSpeakFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.tests.utils import SleepFrame, run_test

from app.agent.fillers import ToolFiller, opening_line
from app.agent.tool_start import ToolStartingFrame
from app.agents.schema import AgentConfig, WebhookTool
from app.core.call_record import CallRecord

FILLER = "जी, एक second।"
WAIT = "बस थोड़ा सा और, अभी check हो रहा है।"


def _config(**tool) -> AgentConfig:
    config = AgentConfig(tools=[WebhookTool(name="lookup", url="https://example.com/lookup", **tool)])
    # Below the field's 1 s floor so the tests don't sleep.
    config.call.tool_wait_secs = 0.2
    return config


def _started(call_id: str = "c1", name: str = "lookup") -> FunctionCallInProgressFrame:
    return FunctionCallInProgressFrame(function_name=name, tool_call_id=call_id, arguments={})


def _finished(call_id: str = "c1", name: str = "lookup") -> FunctionCallResultFrame:
    return FunctionCallResultFrame(function_name=name, tool_call_id=call_id, arguments={}, result={"ok": True})


async def _spoken(config: AgentConfig, frames, context=None) -> tuple[list[str], CallRecord]:
    record = CallRecord("c")
    down, _ = await run_test(ToolFiller(config, record, context), frames_to_send=frames)
    return [f.text for f in down if isinstance(f, TTSSpeakFrame)], record


# ── when to fill ──────────────────────────────────────────────────────────────

def test_the_filler_only_breaks_a_silence():
    config = _config()
    assert opening_line(config, "lookup", quiet=True, turns=1) == FILLER
    assert opening_line(config, "lookup", quiet=False, turns=1) is None
    assert opening_line(config, "end_call", quiet=True, turns=1) is None
    config.call.tool_filler = "  "
    assert opening_line(config, "lookup", quiet=True, turns=1) is None


def test_a_tools_own_line_always_plays_unless_it_will_refuse():
    own = _config(speak_on_start=" Checking. ")
    assert opening_line(own, "lookup", quiet=True, turns=1) == "Checking."
    assert opening_line(own, "lookup", quiet=False, turns=1) == "Checking."
    early = _config(min_agent_turns=2, speak_on_start="Checking.")
    assert opening_line(early, "lookup", quiet=True, turns=1) is None
    assert opening_line(early, "lookup", quiet=True, turns=2) == "Checking."


# ── in the pipeline ───────────────────────────────────────────────────────────

async def test_silent_tool_call_gets_the_filler_then_the_wait_message():
    frames = [LLMFullResponseStartFrame(), _started(), LLMFullResponseEndFrame(), SleepFrame(sleep=0.35), _finished()]
    spoken, record = await _spoken(_config(), frames)
    assert spoken == [FILLER, WAIT]
    assert [(line["text"], line["data"]) for line in record.transcript] == [(FILLER, {"filler": True}), (WAIT, {"filler": True})]


async def test_the_filler_starts_when_the_model_names_the_tool():
    # The line goes out on the name, before the arguments finish, and the call
    # that follows doesn't repeat it.
    frames = [LLMFullResponseStartFrame(), ToolStartingFrame("lookup", "c1"), SleepFrame(sleep=0.05), _started(), _finished()]
    down, _ = await run_test(ToolFiller(_config(), CallRecord("c")), frames_to_send=frames)
    kinds = [type(f).__name__ for f in down if isinstance(f, (TTSSpeakFrame, ToolStartingFrame, FunctionCallInProgressFrame))]
    assert kinds == ["ToolStartingFrame", "TTSSpeakFrame", "FunctionCallInProgressFrame"]
    assert [f.text for f in down if isinstance(f, TTSSpeakFrame)] == [FILLER]


async def test_a_quick_tool_after_the_agent_spoke_stays_quiet():
    frames = [LLMFullResponseStartFrame(), LLMTextFrame("मैं check करती हूँ।"), _started(), _finished(), SleepFrame(sleep=0.35)]
    spoken, record = await _spoken(_config(), frames)
    assert spoken == [] and record.transcript == []


async def test_punctuation_alone_is_not_saying_something():
    spoken, _ = await _spoken(_config(), [LLMFullResponseStartFrame(), LLMTextFrame(" … "), _started(), _finished()])
    assert spoken == [FILLER]


async def test_chained_silent_tool_calls_say_each_line_once_until_the_agent_speaks():
    config = _config()
    frames = [
        LLMFullResponseStartFrame(), _started("c1"), SleepFrame(sleep=0.3), _finished("c1"),
        LLMFullResponseStartFrame(), _started("c2"), SleepFrame(sleep=0.3), _finished("c2"),
        LLMFullResponseStartFrame(), LLMTextFrame("आपका order कल आएगा।"), LLMFullResponseEndFrame(),
        LLMFullResponseStartFrame(), _started("c3"), _finished("c3"),
    ]
    spoken, _ = await _spoken(config, frames)
    assert spoken == [FILLER, WAIT, FILLER]


async def test_speak_on_start_replaces_the_filler_and_is_recorded():
    frames = [LLMFullResponseStartFrame(), LLMTextFrame("ठीक है।"), _started(), _finished()]
    spoken, record = await _spoken(_config(speak_on_start="Checking."), frames)
    assert spoken == ["Checking."] and record.transcript[0]["data"] == {"filler": True}


async def test_end_call_and_disabled_lines_say_nothing():
    config = _config()
    config.call.tool_filler = config.call.tool_wait_message = ""
    frames = [LLMFullResponseStartFrame(), _started(), SleepFrame(sleep=0.3), _finished()]
    assert (await _spoken(config, frames))[0] == []
    hang_up = [LLMFullResponseStartFrame(), _started(name="end_call"), SleepFrame(sleep=0.3)]
    assert (await _spoken(_config(), hang_up))[0] == []


async def test_too_early_tool_counts_turns_from_the_context():
    config = _config(min_agent_turns=2)
    frames = [LLMFullResponseStartFrame(), _started(), _finished()]
    assert (await _spoken(config, frames, LLMContext(messages=[{"role": "assistant", "content": "नमस्ते"}])))[0] == []
    two_turns = LLMContext(messages=[{"role": "assistant", "content": "नमस्ते"}, {"role": "assistant", "content": "ठीक है"}])
    assert (await _spoken(config, frames, two_turns))[0] == [FILLER]


async def test_only_local_direct_tool_receipts_skip_default_filler():
    from app.agents.templates import demo_agent_config

    config = demo_agent_config()
    messages = [{"role": "assistant", "content": "Hi"}, {"role": "user", "content": "हाँ"},
                {"role": "assistant", "content": "Confirm?"}, {"role": "user", "content": "हां, confirm कर दो."}]
    frame = _started(name="update_order")
    frame.arguments = {"action": "confirm"}
    frames = [ToolStartingFrame("update_order", "c1"), frame, _finished(name="update_order")]
    assert (await _spoken(config, frames, LLMContext(messages=messages)))[0] == []
    frame.arguments = {"action": "reschedule"}
    assert (await _spoken(config, frames, LLMContext(messages=messages)))[0] == [FILLER]
    frame.arguments = {"action": "confirm"}
    config.tools[0].url = "https://example.com/orders"
    assert (await _spoken(config, frames, LLMContext(messages=messages)))[0] == [FILLER]


def test_only_stock_local_tools_prepare_receipts():
    from app.agent.fillers import fixed_lines
    from app.agent.order_replies import CANCELLED, CONFIRMED, ROUTINE_LINES
    from app.agents.templates import demo_agent_config

    config = demo_agent_config()
    assert {CONFIRMED, CANCELLED, *ROUTINE_LINES}.issubset(fixed_lines(config))
    config.tools[0].url = "https://example.com/orders"
    assert not {CONFIRMED, CANCELLED, *ROUTINE_LINES}.intersection(fixed_lines(config))
