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
