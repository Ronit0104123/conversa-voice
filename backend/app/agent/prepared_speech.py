"""
Azure audio for words the agent has said before, or is sure to say.

Azure takes 0.15-0.2 s to the first audio of every request, and much of what
opens a reply repeats: "जी, एक second।", "ठीक है,", the caller's name. So a
second synthesizer makes a copy of the call's fixed lines as it starts, and
of each short opening after it is first spoken. The copy is remembered across
calls, and the next request for exactly that SSML plays it at once.

The service asks for speech as before. A remembered clip is Azure's own
events played into the service's handlers, so audio, word timings and the
rest behave as for a live request.
"""
from __future__ import annotations

import asyncio
import html
import re
from collections import OrderedDict, deque
from types import SimpleNamespace
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from loguru import logger

MAX_REMEMBERED = 128  # clips; a short opening is about 0.1 MB

Handlers = Dict[str, Callable[[Any], None]]  # synthesizing, word, completed
Key = Tuple[int, str]  # sample rate, SSML (voice and speed are in it)
Events = List[Tuple[str, Any]]


class SpeechMemory:
    """Finished clips, least recently used dropped first."""

    def __init__(self, limit: int = MAX_REMEMBERED) -> None:
        self._limit, self._clips = limit, OrderedDict()

    def get(self, key: Key) -> Optional[Events]:
        events = self._clips.get(key)
        if events is not None:
            self._clips.move_to_end(key)
        return events

    def put(self, key: Key, events: Events) -> None:
        self._clips[key] = events
        self._clips.move_to_end(key)
        while len(self._clips) > self._limit:
            self._clips.popitem(last=False)


MEMORY = SpeechMemory()  # shared by every call in the process


class PreparedSynthesizer:
    """The live synthesizer, plus a spare one that fills the memory.

    Everything else (stop_speaking, the live signals) is the live synthesizer's.
    All methods run on the event loop; Azure's callbacks hop onto it.
    """

    def __init__(
        self,
        live: Any,
        spare: Any,
        handlers: Handlers,
        sample_rate: int,
        *,
        memory: SpeechMemory = MEMORY,
        loop: Optional[asyncio.AbstractEventLoop] = None,
    ) -> None:
        self.live, self._spare, self._handlers = live, spare, handlers
        self._rate, self._memory = sample_rate, memory
        self._private: set[Key] = set()
        self._call_memory = SpeechMemory()
        self._loop = loop or asyncio.get_running_loop()
        self._asked: Deque[Key] = deque()
        self._active: Key | None = None
        self._result_id: str | None = None
        self._events: Events = []
        self._closed = False
        self._playing = False  # the current request is a remembered clip
        spare.synthesis_started.connect(lambda evt: self._hop(self._started, evt.result.result_id))
        spare.synthesizing.connect(
            lambda evt: self._hop_event(evt.result.result_id, "synthesizing", result=SimpleNamespace(audio_data=evt.result.audio_data))
        )
        spare.synthesis_word_boundary.connect(
            lambda evt: self._hop_event(evt.result_id, "word", text=evt.text, audio_offset=evt.audio_offset)
        )
        spare.synthesis_completed.connect(
            lambda evt: self._hop_event(evt.result.result_id, "completed", result=SimpleNamespace(audio_duration=evt.result.audio_duration))
        )
        spare.synthesis_canceled.connect(lambda evt: self._hop(self._cancelled, evt.result.result_id))

    def __getattr__(self, name: str) -> Any:
        return getattr(self.live, name)

    def _cache(self, key: Key) -> SpeechMemory:
        return self._call_memory if key in self._private else self._memory

    def prepare(self, ssml: str, *, private: bool = False) -> None:
        """Make a copy of `ssml`'s audio in the background, unless there is one."""
        key = (self._rate, ssml)
        if private:
            self._private.add(key)
        if self._closed or self._cache(key).get(key) is not None or key in self._asked or key == self._active:
            return
        self._asked.append(key)
        self._start_next()

    def _start_next(self) -> None:
        # Azure can start concurrent requests out of submission order. Never
        # infer a request's text by pairing two independently ordered queues.
        while self._asked and self._active is None and not self._closed:
            self._active = self._asked.popleft()
            self._events = []
            self._result_id = None
            try:
                self._spare.speak_ssml_async(self._active[1])
            except Exception as exc:
                logger.warning(f"Preparing audio failed: {type(exc).__name__}")
                self._active = None

    def speak_ssml_async(self, ssml: str) -> Any:
        key = (self._rate, ssml)
        events = self._cache(key).get(key)
        self._playing = events is not None
        if events is None:
            return self.live.speak_ssml_async(ssml)
        logger.debug("prepared speech: playing a remembered clip")
        for kind, event in events:
            self._handlers[kind](event)
        return None

    def detach(self) -> bool:
        """Forget the current request. True if it was a clip, so Azure isn't speaking."""
        playing, self._playing = self._playing, False
        return playing

    def close(self) -> None:
        self._closed = True
        self._asked.clear()
        self._active = None
        try:
            self._spare.stop_speaking_async().get()
        except Exception as exc:
            logger.warning(f"Azure stop failed during cleanup: {type(exc).__name__}")
        finally:
            for name in ("synthesis_started", "synthesizing", "synthesis_word_boundary", "synthesis_completed", "synthesis_canceled"):
                getattr(self._spare, name).disconnect_all()

    # ── the spare synthesizer's callbacks ─────────────────────────────────────
    def _hop(self, fn: Callable, *args: Any) -> None:
        self._loop.call_soon_threadsafe(fn, *args)

    def _hop_event(self, result_id: str, kind: str, **event: Any) -> None:
        self._hop(self._event, result_id, kind, SimpleNamespace(**event))

    def _started(self, result_id: str) -> None:
        if self._active is not None and self._result_id is None:
            self._result_id = result_id

    def _cancelled(self, result_id: str) -> None:
        if self._active is not None and self._result_id in (None, result_id):
            self._active = None
            self._start_next()

    def _event(self, result_id: str, kind: str, event: Any) -> None:
        key = self._active
        if key is None or result_id != self._result_id:
            return
        self._events.append((kind, event))
        if kind == "completed":
            # Verify text from Azure's word boundaries independently of the
            # callback order. A miss costs one live synthesis, never a wrong line.
            expected = html.unescape(re.sub(r"<[^>]+>", "", key[1]))
            actual = "".join(evt.text for name, evt in self._events if name == "word")
            audio = any(evt.result.audio_data for name, evt in self._events if name == "synthesizing")
            if audio and actual and "".join(expected.split()) == "".join(actual.split()):
                self._cache(key).put(key, self._events)
            else:
                logger.debug("prepared speech: discarding unverified clip")
            self._active = None
            self._start_next()
