"""
Speech sanitizer: sits between the LLM and TTS.

Some open models (gpt-oss via Ollama in particular) occasionally write a tool
call into their spoken reply instead of making a real tool call, e.g.
`{"name":"verify_patient","arguments":{...}}`, or emit runs of dots. None of
that should ever be spoken or shown, and the guessed arguments in a leaked
call can't be trusted, so it is dropped rather than executed.

Works on streamed tokens: JSON can span many LLMTextFrames, so we track brace
depth across frames within one response.
"""
from __future__ import annotations

import re

from pipecat.frames.frames import Frame, LLMFullResponseEndFrame, LLMFullResponseStartFrame, LLMTextFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

_DOT_RUN = re.compile(r"(?:\s*\.){3,}")
_CONTROL_TOKENS = re.compile(r"<\|[^|>]*\|>|```(?:json)?")


def clean_chunk(text: str, depth: int) -> tuple[str, int]:
    """Remove {...} spans (tracking depth across chunks), control tokens and dot runs."""
    out = []
    for ch in text:
        if ch == "{":
            depth += 1
            continue
        if ch == "}" and depth > 0:
            depth -= 1
            continue
        if depth == 0:
            out.append(ch)
    cleaned = _CONTROL_TOKENS.sub("", "".join(out))
    cleaned = _DOT_RUN.sub(".", cleaned)
    return cleaned, depth


class SpeechSanitizer(FrameProcessor):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._depth = 0
        self._last_char = ""

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, (LLMFullResponseStartFrame, LLMFullResponseEndFrame)):
            self._depth = 0
            self._last_char = ""
        elif isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM:
            cleaned, self._depth = clean_chunk(frame.text, self._depth)
            # Avoid ".." when a dot run was collapsed right after a period.
            if cleaned.startswith(".") and self._last_char == ".":
                cleaned = cleaned[1:]
            if not cleaned:
                return
            self._last_char = cleaned.rstrip()[-1:] or self._last_char
            frame.text = cleaned
        await self.push_frame(frame, direction)
