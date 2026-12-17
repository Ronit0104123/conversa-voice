"""
Tell the pipeline a tool call is coming as soon as the model names it.

OpenAI streams a tool call as its name, then the arguments in pieces, and
Pipecat runs the call only after the stream ends. Order tools take about
170 ms to stream their arguments. ToolStartingFrame goes out with the name,
so ToolFiller can start the hold line ("जी, एक second।") while the arguments
are still arriving.

The frame goes through the LLM's speculation gate like the reply text. A
speculative reply that withdraws before its turn is confirmed drops it too,
so the caller hears nothing for a tool call that never runs.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from pipecat.frames.frames import DataFrame
from pipecat.services.openai.llm import OpenAILLMService


@dataclass
class ToolStartingFrame(DataFrame):
    """The model began a call to `function_name`; its arguments are still streaming."""

    function_name: str
    tool_call_id: str


class _Watched:
    """Pass a chunk stream through unchanged, showing each chunk to `seen` first."""

    def __init__(self, stream, seen) -> None:
        self._stream, self._seen = stream, seen

    def __aiter__(self):
        return self._chunks()

    async def _chunks(self):
        async for chunk in self._stream:
            await self._seen(chunk)
            yield chunk

    async def close(self) -> None:
        close = getattr(self._stream, "close", None) or getattr(self._stream, "aclose", None)
        if close is not None:
            await close()


class ToolAnnouncingLLMService(OpenAILLMService):
    """OpenAILLMService that pushes ToolStartingFrame on each tool call's first chunk."""

    # Told when a held (speculative) reply is dropped because it wants a tool
    # call, so the turn strategy runs the committed turn instead of keeping it.
    on_speculation_withdrawn: Optional[Callable[[], None]] = None

    async def run_function_calls(self, function_calls):
        if function_calls and self._speculation_gate.is_speculating and self.on_speculation_withdrawn:
            self.on_speculation_withdrawn()
        await super().run_function_calls(function_calls)

    async def get_chat_completions(self, context):
        stream = await super().get_chat_completions(context)
        return _Watched(stream, self._announce)

    async def _announce(self, chunk) -> None:
        if not chunk.choices or not chunk.choices[0].delta:
            return
        for call in chunk.choices[0].delta.tool_calls or ():
            if call.id and call.function and call.function.name:
                await self.push_frame(ToolStartingFrame(call.function.name, call.id))
