"""
Acknowledge the caller at once when the reply itself will be slow.

When the caller's turn ends, replies the agent answers without the LLM start
in tens of milliseconds, but an LLM reply needs its first words (about 0.7 s
from OpenAI) and then its first clause (about 0.4 s more) before Azure can say
anything. If no reply has reached the TTS `delay_secs` after the caller
stopped talking, this says the agent's short acknowledgment ("जी,") from a
remembered clip and the reply follows when it is ready, as a person would.

- The delay counts from the end of the caller's speech (VAD stop less its
  stop_secs), not from the end of the turn: callers pause up to about 1 s
  between sentences (some Azure caller voices in our tests: 1.0–1.1 s), and
  an acknowledgment late in that pause talks over the next one. The default
  delay, 0.8 s, puts the 0.5 s "जी," inside the pause; 1.1 s collided more.
  It also waits MIN_AFTER_TURN_SECS after the turn ends, so a reply that needs
  no LLM goes first.
- Only when the caller is `awaiting_reply`: they asked something, asked for
  something plainly ("cancel कर दो", "cancel करना है") or denied the order. In
  eight test sweeps those turns were never followed by more speech, while
  polite sign-offs and remarks ("confirm कर दीजिए", "ठीक रहेगा", "ज़रूरत नहीं
  है") often were ("…धन्यवाद"), so there the reply comes without one.
- Only when the turn's end is `sure`: in bot.py, Smart Turn itself judged it
  over and the caller said more than one word. A turn ended by a fallback (a
  finished sentence Smart Turn called incomplete, the wait cap) or a lone
  "क्या?" is more often followed by more speech, which a quick sound would
  talk over.
- Nothing is said while the agent is speaking, or once any reply, filler or
  receipt has started; any new caller speech cancels it.
- The reply's own leading "जी" is dropped after an acknowledgment, so the
  caller never hears it twice.
- The acknowledgment never joins the LLM context; the call transcript marks it
  as a filler.

Sits right before TTS, after ToolFiller, so it sees every line the caller will
hear.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Callable, List, Optional

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMTextFrame,
    TTSSpeakFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from app.core.call_record import CallRecord

MIN_AFTER_TURN_SECS = 0.1  # a reply that needs no LLM starts within ~15 ms of the turn ending

_END = r"(?:\s+(?:please|प्लीज़|प्लीज|यार))?[\s।.,!?]*$"
_AWAITING = re.compile(
    r"(?:\?\s*$"
    r"|(?:कर|भेज|करवा|बता|दे|बदल|हटा)\s+(?:दो|देना)" + _END +
    r"|(?:करना|करवाना|बदलना|बदलवाना|चाहना)\s+(?:है|था)" + _END +
    r"|(?:चाहता|चाहती)\s+(?:हूं|हूँ)" + _END +
    r"|चाहिए" + _END +
    r"|order\s+(?:नहीं|नही)\s+(?:किया|दिया|मंगाया|मँगाया)(?:\s+(?:है|था))?" + _END +
    r"|(?:बोलिए|बोलो|बताइए|बताओ)" + _END + ")",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W_]")
# A word with its Devanagari vowel signs, which \w leaves out; not the danda.
_WORDS = re.compile(r"[\w\u0900-\u0963\u0966-\u097F]+")


def awaiting_reply(text: str) -> bool:
    """Whether the caller's words leave them waiting for the agent. English
    callers get no Hindi "जी,"."""
    return bool(re.search(r"[\u0900-\u097F]", text) and _AWAITING.search(text.strip()))


def _first_word(text: str) -> str:
    return next(iter(_WORDS.findall(text)), "")


def drop_leading(ack: str, text: str) -> str:
    """`text` without a leading repeat of the acknowledgment's first word.

    "जी, आपका order…" → "आपका order…"; "जीत गए" and "जी हाँ" keep their words
    except the bare repeat ("जी हाँ" → "हाँ")."""
    word = _first_word(ack)
    if not word:
        return text
    return re.sub(rf"^\s*{re.escape(word)}(?:\s*[,،।.!]\s*|\s+)(?=\S)", "", text, count=1)


def _decided(ack: str, text: str) -> bool:
    """Whether `text` is long enough to know if it starts with the ack word."""
    word = _first_word(ack)
    stripped = text.lstrip()
    return len(stripped) > len(word) and (not stripped.startswith(word) or len(stripped) > len(word) + 1)


class QuickAcknowledgment(FrameProcessor):
    def __init__(self, text: str, delay_secs: float, record: Optional[CallRecord] = None,
                 sure: Optional[Callable[[], bool]] = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._sure = sure or (lambda: True)
        self._text, self._delay, self._record = text.strip(), delay_secs, record
        self._timer: Optional[asyncio.Task] = None
        self._bot_speaking = False
        self._acked = False  # an acknowledgment was said and the reply hasn't started yet
        self._held: List[LLMTextFrame] = []  # reply text held to drop a repeated "जी"
        self._speech_end: Optional[float] = None  # wall clock: the caller's last speech ended

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction == FrameDirection.UPSTREAM:
            if isinstance(frame, BotStartedSpeakingFrame):
                self._bot_speaking = True
                await self._stop_timer()
            elif isinstance(frame, BotStoppedSpeakingFrame):
                self._bot_speaking = False
            await self.push_frame(frame, direction)
            return

        if isinstance(frame, VADUserStoppedSpeakingFrame):
            self._speech_end = frame.timestamp - frame.stop_secs
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self._speech_end = None
            await self._stop_timer()
        elif isinstance(frame, UserStoppedSpeakingFrame):
            await self._stop_timer()
            if self._text and not self._bot_speaking and self._sure():
                after_speech = (self._speech_end + self._delay - time.time()) if self._speech_end else self._delay
                self._timer = self.create_task(self._acknowledge_later(max(after_speech, MIN_AFTER_TURN_SECS)))
        elif isinstance(frame, (UserStartedSpeakingFrame, InterruptionFrame)):
            await self._stop_timer()
            self._acked = False
            self._held = []
        elif isinstance(frame, (EndFrame, CancelFrame)):
            await self._stop_timer()
        elif isinstance(frame, LLMTextFrame) and (self._held or _WORD.search(frame.text)):
            await self._stop_timer()
            if self._acked:
                self._held.append(frame)
                if _decided(self._text, "".join(f.text for f in self._held)):
                    await self._release_held()
                return
        elif isinstance(frame, TTSSpeakFrame) and _WORD.search(frame.text):
            await self._stop_timer()
            await self._release_held()
            if self._acked:
                self._acked = False
                text = drop_leading(self._text, frame.text)
                if text != frame.text:
                    frame = TTSSpeakFrame(text, append_to_context=frame.append_to_context)
        elif isinstance(frame, LLMFullResponseEndFrame):
            await self._release_held()
        elif self._held:
            await self._release_held()
        await self.push_frame(frame, direction)

    async def cleanup(self) -> None:
        await self._stop_timer()
        await super().cleanup()

    async def _release_held(self) -> None:
        if not self._held:
            return
        held, self._held = self._held, []
        self._acked = False
        text = drop_leading(self._text, "".join(f.text for f in held))
        if text.strip():
            await self.push_frame(LLMTextFrame(text))

    async def _acknowledge_later(self, wait: float) -> None:
        await asyncio.sleep(wait)
        self._timer = None
        if self._bot_speaking:
            return
        self._acked = True
        if self._record is not None:
            self._record.add_line("assistant", self._text, data={"filler": True, "acknowledgment": True})
        await self.push_frame(TTSSpeakFrame(self._text, append_to_context=False))

    async def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            await self.cancel_task(timer)
