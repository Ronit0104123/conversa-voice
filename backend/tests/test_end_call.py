"""end_call in the same reply as another tool: wait for that tool first.

Found by the stress suite (evals/stress/cod.yaml): to a caller's "नहीं" the
model called update_order(cancel) and end_call("आपका order cancel हो गया है")
together, so the goodbye claimed a result nobody had seen yet.
"""
import asyncio
from types import SimpleNamespace

from app.agent import tools
from app.agent.state import CallState


class LLMWithCalls:
    """The LLM service as end_call sees it: frames it pushes, calls in flight."""

    def __init__(self):
        self.frames = []
        self._function_call_tasks = {}

    async def push_frame(self, frame):
        self.frames.append(frame)

    def running(self, task, name, call_id):
        self._function_call_tasks[task] = SimpleNamespace(function_name=name, tool_call_id=call_id)


def end_call_params(llm, state):
    results = []

    async def result_callback(result, properties=None):
        results.append(result)

    context = SimpleNamespace(get_messages=lambda: [{"role": "user", "content": "ठीक है, धन्यवाद"}])
    params = SimpleNamespace(
        app_resources=state, arguments={"farewell": "आपका order cancel हो गया है"}, result_callback=result_callback,
        llm=llm, context=context, tool_call_id="call-end", pipeline_worker=None,
    )
    return params, results


async def test_end_call_waits_for_a_tool_from_the_same_reply():
    state, llm = CallState(session_id="c"), LLMWithCalls()
    update = asyncio.get_running_loop().create_future()  # update_order, still waiting on its webhook
    llm.running(update, "update_order", "call-update")
    llm.running(asyncio.current_task(), "end_call", "call-end")
    params, results = end_call_params(llm, state)
    await tools.end_call(params)
    assert results[-1]["error"] == "tool_still_running" and "update_order" in results[-1]["instruction"]
    assert not state.ending and llm.frames == []

    update.set_result(None)  # its result is in; the model's next end_call goes through
    await tools.end_call(params)
    assert results[-1] == {"ended": True} and state.ending
    assert [type(f).__name__ for f in llm.frames] == ["TTSSpeakFrame", "EndWorkerFrame"]


async def test_end_call_alone_hangs_up():
    state, llm = CallState(session_id="c"), LLMWithCalls()
    llm.running(asyncio.current_task(), "end_call", "call-end")
    params, results = end_call_params(llm, state)
    await tools.end_call(params)
    assert results[-1] == {"ended": True}

