"""
Speech sanitizer: sits between the LLM and TTS.

Some open models (gpt-oss via Ollama in particular) occasionally write a tool
call into their spoken reply instead of making a real tool call, e.g.
`{"name":"book_table","arguments":{...}}`, or emit runs of dots. None of
that should ever be spoken or shown, and the guessed arguments in a leaked
call can't be trusted, so it is dropped rather than executed.

Works on streamed tokens: JSON can span many LLMTextFrames, so we track brace
depth across frames within one response.

It also keeps replies voice-short no matter what the model writes, per the
agent's CallConfig: a reply ends at its first question (one_question_per_turn)
and/or at the first sentence end after `max_reply_words` words (0 = no cap).
The rest is dropped, so the caller never hears a monologue and the
conversation history holds only what was actually said. A ReplyCutFrame then
tells the TTS to speak the kept text without waiting for the LLM to finish.
"""
from __future__ import annotations

import re

from pipecat.frames.frames import (
    Frame,
    InterimTranscriptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TranscriptionFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from app.agent.first_clause import ReplyCutFrame

_DOT_RUN = re.compile(r"(?:\s*\.){3,}")
_CONTROL_TOKENS = re.compile(r"<\|[^|>]*\|>|```(?:json)?")


def limit_reply(chunk: str, said_so_far: str, max_words: int = 0, one_question: bool = True) -> tuple[str, bool]:
    """Trim `chunk` so the reply ends at its first question mark (one_question),
    or at the first sentence end once it passes `max_words` (0 = no word cap).
    Returns (kept_text, reply_done)."""
    for i, ch in enumerate(chunk):
        if ch == "?" and one_question:
            return chunk[: i + 1], True
        if max_words and ch in ".!?।॥" and len((said_so_far + chunk[:i]).split()) >= max_words:
            # Don't cut inside numbers / abbreviations ("4.5", "Dr.") – need a space or end next.
            nxt = chunk[i + 1 : i + 2]
            if nxt in ("", " ", "\n"):
                return chunk[: i + 1], True
    return chunk, False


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
    """Between LLM and TTS: drop leaked tool JSON / junk, enforce reply length."""

    def __init__(self, max_words: int = 0, one_question: bool = True, **kwargs) -> None:
        super().__init__(**kwargs)
        self._max_words = max(0, int(max_words))
        self._one_question = one_question
        self._depth = 0
        self._last_char = ""
        self._said = ""
        self._done = False

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, (LLMFullResponseStartFrame, LLMFullResponseEndFrame)):
            self._depth = 0
            self._last_char = ""
            self._said = ""
            self._done = False
        elif isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM:
            if self._done:
                return
            cleaned, self._depth = clean_chunk(frame.text, self._depth)
            cleaned, self._done = limit_reply(cleaned, self._said, self._max_words, self._one_question)
            self._said += cleaned
            # Avoid ".." when a dot run was collapsed right after a period.
            if cleaned.startswith(".") and self._last_char == ".":
                cleaned = cleaned[1:]
            if cleaned:
                self._last_char = cleaned.rstrip()[-1:] or self._last_char
                frame.text = cleaned
                await self.push_frame(frame, direction)
            if self._done:
                await self.push_frame(ReplyCutFrame(), direction)
            return
        await self.push_frame(frame, direction)


# ── caller-side: drop transcripts that are noise, not speech ──────────────────
_FILLERS = {"uh", "um", "umm", "hmm", "hm", "ah", "eh", "er", "mm", "mhm", "huh"}


def is_noise_transcript(text: str) -> bool:
    """True for transcripts that are almost certainly background noise or a
    clipped fragment: only punctuation, filler sounds, or a lone 1–2 digit
    number ("3.", "6."). Real short answers ("Yes", "No", "1988") pass."""
    words = re.findall(r"[^\W_]+", text.lower())
    if not words:
        return True
    if all(w in _FILLERS for w in words):
        return True
    return len(words) == 1 and words[0].isdigit() and len(words[0]) <= 2


class TranscriptFilter(FrameProcessor):
    """Sits right after STT; swallows noise-only transcripts so the agent
    never answers (or acts on) a cough or a clipped syllable."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._after_turn = False
        self._speech_detected = False
        self._vad_stopped = False

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        # The user aggregator broadcasts VAD and turn events back upstream.
        # A trailing interim after a completed turn can interrupt the answer
        # with no new speech. Still accept finals if VAD missed a short reply.
        if isinstance(frame, UserStoppedSpeakingFrame):
            self._after_turn = True
            self._speech_detected = False
            self._vad_stopped = False
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self._after_turn = False
            self._speech_detected = True
            self._vad_stopped = False
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._vad_stopped = self._speech_detected
        elif isinstance(frame, InterimTranscriptionFrame) and self._after_turn:
            return
        elif isinstance(frame, (TranscriptionFrame, InterimTranscriptionFrame)) and is_noise_transcript(frame.text):
            # A spoken party size, time or address fragment can be just "4".
            if not (self._speech_detected and re.fullmatch(r"\s*\d{1,2}[.,!?।]?\s*", frame.text)):
                return
        # Deepgram may close the segment on its own just before receiving
        # Finalize. When both endpoint detectors agree, let Smart Turn use
        # the final text immediately instead of waiting for the STT timeout.
        if (isinstance(frame, TranscriptionFrame) and self._vad_stopped
                and getattr(frame.result, "is_final", False) and getattr(frame.result, "speech_final", False)):
            frame.finalized = True
        await self.push_frame(frame, direction)
