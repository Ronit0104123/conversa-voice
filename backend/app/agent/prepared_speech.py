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
        self._loop = loop or asyncio.get_running_loop()
        self._asked: Deque[Key] = deque()  # requests Azure hasn't started on
        self._making: Dict[str, Tuple[Key, Events]] = {}  # by Azure's result id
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
        spare.synthesis_canceled.connect(lambda evt: self._hop(self._making.pop, evt.result.result_id, None))

    def __getattr__(self, name: str) -> Any:
        return getattr(self.live, name)

    def prepare(self, ssml: str) -> None:
        """Make a copy of `ssml`'s audio in the background, unless there is one."""
        key = (self._rate, ssml)
        if self._memory.get(key) is not None or key in self._asked or any(k == key for k, _ in self._making.values()):
            return
        self._asked.append(key)
        self._spare.speak_ssml_async(ssml)

    def speak_ssml_async(self, ssml: str) -> Any:
        events = self._memory.get((self._rate, ssml))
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
        if self._asked:  # Azure takes requests one at a time, in order
            self._making[result_id] = (self._asked.popleft(), [])

    def _event(self, result_id: str, kind: str, event: Any) -> None:
        if result_id not in self._making:
            return
        key, events = self._making[result_id]
        events.append((kind, event))
        if kind == "completed":
            del self._making[result_id]
            self._memory.put(key, events)
