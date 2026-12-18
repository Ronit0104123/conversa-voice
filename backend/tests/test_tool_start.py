from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.agent.tool_start import ToolAnnouncingLLMService, ToolStartingFrame, _Watched


def _chunk(content=None, calls=None):
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content, tool_calls=calls))])


def _call(id=None, name=None, args=None):
    return SimpleNamespace(id=id, index=0, function=SimpleNamespace(name=name, arguments=args))


class _Stream:
    def __init__(self, chunks):
        self.chunks, self.closed = chunks, False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def close(self):
        self.closed = True


async def test_the_tool_is_announced_on_its_first_chunk_only():
    chunks = [
        _chunk(content="ठीक"),
        _chunk(calls=[_call(id="c1", name="update_order", args="")]),
        _chunk(calls=[_call(args='{"order_id": "ZV1"}')]),
        SimpleNamespace(choices=[]),
    ]
    stream = _Stream(chunks)
    llm = SimpleNamespace(push_frame=AsyncMock())
    watched = _Watched(stream, lambda chunk: ToolAnnouncingLLMService._announce(llm, chunk))
    assert [c async for c in watched] == chunks
    (frame,), _ = llm.push_frame.call_args
    assert llm.push_frame.await_count == 1
    assert isinstance(frame, ToolStartingFrame)
    assert (frame.function_name, frame.tool_call_id) == ("update_order", "c1")
    await watched.close()
    assert stream.closed


async def test_a_held_reply_that_wants_a_tool_tells_the_turn_strategy():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from pipecat.services.openai.llm import OpenAILLMService

    from app.agent.tool_start import ToolAnnouncingLLMService

    llm = ToolAnnouncingLLMService(api_key="k")
    told = []
    llm.on_speculation_withdrawn = lambda: told.append(True)
    base = AsyncMock()
    OpenAILLMService_run = OpenAILLMService.run_function_calls
    try:
        OpenAILLMService.run_function_calls = base
        llm._speculation_gate = SimpleNamespace(is_speculating=False)
        await llm.run_function_calls(["call"])
        llm._speculation_gate = SimpleNamespace(is_speculating=True)
        await llm.run_function_calls(["call"])
    finally:
        OpenAILLMService.run_function_calls = OpenAILLMService_run
    assert told == [True] and base.await_count == 2


async def test_local_orders_require_the_matching_final_and_gate_release(monkeypatch):
    import asyncio
    from pipecat.frames.frames import (
        EagerEndOfTurnCancelFrame, InterruptionFrame, UserStoppedSpeakingFrame,
    )
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.services.openai.llm import OpenAILLMService

    run = AsyncMock()
    monkeypatch.setattr(OpenAILLMService, "run_function_calls", run)
    monkeypatch.setattr(FrameProcessor, "push_frame", AsyncMock())
    llm = ToolAnnouncingLLMService(api_key="k")
    llm.hold_local_orders = True
    calls = [SimpleNamespace(function_name="update_order") for _ in range(2)]

    async def choose():
        llm._speculation_gate.begin_speculation(True)
        task = asyncio.create_task(llm.run_function_calls(calls))
        await asyncio.sleep(0)
        assert llm._order_wait is not None
        run.assert_not_awaited()
        return task

    for cancellation in (EagerEndOfTurnCancelFrame(), InterruptionFrame()):
        task = await choose()
        await llm.push_frame(cancellation)
        await task
        run.assert_not_awaited()
    task = await choose()
    llm.settle_order("redone")
    await task
    run.assert_not_awaited()
    task = await choose()
    llm.settle_order("kept")
    await asyncio.sleep(0)
    run.assert_not_awaited()
    await llm.push_frame(UserStoppedSpeakingFrame())
    await task
    run.assert_awaited_once_with(calls)
    assert not llm._speculation_gate.is_speculating and llm._order_wait is None


async def test_unconfirmed_order_timeout_withdraws_without_executing(monkeypatch):
    from pipecat.frames.frames import EagerEndOfTurnCancelFrame

    llm = ToolAnnouncingLLMService(api_key="k")
    llm.hold_local_orders = True
    llm.ORDER_WAIT_SECS = 0.01
    llm._speculation_gate.begin_speculation(True)
    told = []
    llm.on_speculation_withdrawn = lambda: told.append(True)
    monkeypatch.setattr(llm, "broadcast_frame", AsyncMock())
    await llm.run_function_calls([SimpleNamespace(function_name="update_order")])
    llm.broadcast_frame.assert_awaited_once_with(EagerEndOfTurnCancelFrame)
    assert told == [True] and llm._order_wait is None


async def test_tool_completed_while_a_matched_stop_frame_is_in_transit(monkeypatch):
    import asyncio
    from pipecat.frames.frames import UserStoppedSpeakingFrame
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.services.openai.llm import OpenAILLMService

    run = AsyncMock()
    monkeypatch.setattr(OpenAILLMService, "run_function_calls", run)
    monkeypatch.setattr(FrameProcessor, "push_frame", AsyncMock())
    llm = ToolAnnouncingLLMService(api_key="k")
    llm.hold_local_orders = True
    calls = [SimpleNamespace(function_name="update_order")]
    llm._speculation_gate.begin_speculation(True)
    llm.settle_order("kept")
    task = asyncio.create_task(llm.run_function_calls(calls))
    await asyncio.sleep(0)
    run.assert_not_awaited()
    await llm.push_frame(UserStoppedSpeakingFrame())
    await task
    run.assert_awaited_once_with(calls)
