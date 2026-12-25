"""
Azure TTS that keeps its connection warm between replies.

Pipecat interrupts the TTS every time the caller starts talking, even when
the agent is silent, and Pipecat's Azure service answers every interruption
with stop_speaking(), which drops Azure's connection. The first sentence of
the next reply then waits for a fresh one: 0.65-0.8 s to first audio instead
of 0.1-0.2 s (measured against centralindia), a pause callers hear before
nearly every answer.

Here Azure is stopped only while it is synthesizing (a real barge-in). After
such a stop, and at the start of the call, a short silent request warms a
new connection; its audio and events are dropped, and a reply waits for it
rather than racing it.

The warm-up ends at Azure's completed event, not when its request returns:
the request can return first, and a completed event let through after that
would end the next reply before its audio (a silent greeting). A reply that
waits for a slow warm-up keeps its audio context alive meanwhile: Pipecat
closes a context that gets nothing for 3 s as "completed with no audio" and
drops the audio that comes after (the other cause of silent greetings).

Azure's SDK fetches compressed audio by default and decodes it locally:
above 8 kHz that is MP3 through Apple's codec on macOS, which has crashed
the server (SIGSEGV in CSpxAppleCodecAdapter). The synthesizer here asks for
raw PCM instead.

Azure starts every clip with 0.15-0.2 s of silence, which the caller waits
through before each reply (its own mstts:silence setting removes only 0.05 s
of it). The silence at the start of a reply is cut here.

The call's fixed lines and the short openings of replies are remembered, so
saying them again costs no synthesis time (app/agent/prepared_speech.py).
"""
from __future__ import annotations

import asyncio
import time
from typing import AsyncGenerator, Iterable, Optional

import numpy as np
from azure.cognitiveservices.speech import PropertyId, SpeechSynthesizer

from loguru import logger
from pipecat.frames.frames import ErrorFrame, Frame, InterruptionFrame, StartFrame, TTSAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessorSetup
from pipecat.services.azure.tts import AzureTTSService

from app.agent.first_clause import ReplyCutFrame, speak_held_text
from app.agent.prepared_speech import PreparedSynthesizer

AUDIO_IDLE_TIMEOUT_SECS = 2.5
WARM_UP_BREAK_MS = 50
WARM_UP_END_TIMEOUT_SECS = 2.0
WARM_UP_KEEPALIVE_SECS = 1.0  # well under Pipecat's 3 s stop_frame_timeout_s
SLOW_WARM_UP_SECS = 1.0
SILENCE_PEAK = 100  # int16, about -50 dBFS: Azure's leading silence is all but zero
LEAD_KEEP_SECS = 0.03  # silence left before the first sound, so a soft onset isn't clipped
LEAD_MAX_TRIM_SECS = 0.5  # longer than this is a pause someone meant
REMEMBER_MAX_WORDS = 8  # a reply's opening no longer than this is kept for next time


class _LeadingSilence:
    """Cuts the silence at the start of a clip that arrives in chunks (16-bit mono)."""

    def __init__(self, sample_rate: int):
        self._sample_rate = sample_rate
        self._keep = int(sample_rate * LEAD_KEEP_SECS) * 2
        self._max = int(sample_rate * LEAD_MAX_TRIM_SECS) * 2
        self._held = b""
        self._dropped = 0
        self.done = False

    @property
    def dropped_secs(self) -> float:
        return self._dropped / (2 * self._sample_rate)

    def feed(self, audio: bytes) -> bytes:
        """The part of `audio` to play; empty while there is only silence."""
        if self.done:
            return audio
        data = self._held + audio
        samples = np.frombuffer(data, dtype=np.int16, count=len(data) // 2)
        sound = np.flatnonzero((samples > SILENCE_PEAK) | (samples < -SILENCE_PEAK))
        if not len(sound):
            cut = max(len(data) - self._keep, 0) // 2 * 2
            if self._dropped + cut <= self._max:
                self._held, self._dropped = data[cut:], self._dropped + cut
                return b""
        start = max(int(sound[0]) * 2 - self._keep, 0) if len(sound) else 0
        start = min(start, self._max - self._dropped)
        self.done, self._held, self._dropped = True, b"", self._dropped + start
        return data[start:]


TAIL_KEEP_SECS = 0.12  # silence left after the last sound of a tight line


class _TrailingSilence:
    """Holds back silence at the end of a clip and drops it at the end (16-bit mono).

    Azure pads a very short line ("जी,") to about 1.8 s; its 1.3 s of trailing
    silence would keep the agent "speaking" and hold the reply behind it."""

    def __init__(self, sample_rate: int):
        self.sample_rate = sample_rate
        self._keep = int(sample_rate * TAIL_KEEP_SECS) * 2
        self._held = b""

    def feed(self, audio: bytes) -> bytes:
        """The part of `audio` safe to play now: everything up to its last sound."""
        data = self._held + audio
        samples = np.frombuffer(data, dtype=np.int16, count=len(data) // 2)
        sound = np.flatnonzero((samples > SILENCE_PEAK) | (samples < -SILENCE_PEAK))
        end = (int(sound[-1]) + 1) * 2 if len(sound) else 0
        self._held = data[end:]
        return data[:end]

    def finish(self) -> bytes:
        """What to play of the held silence once the clip has ended."""
        held, self._held = self._held[: self._keep], b""
        return held


class WarmAzureTTSService(AzureTTSService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._synthesizing = False
        self._muted = False  # a warm-up is running: its events aren't for the call
        self._warming: Optional[asyncio.Task] = None
        self._warm_up_ended: Optional[asyncio.Event] = None
        self._warm_up_loop: Optional[asyncio.AbstractEventLoop] = None
        self._trimmed_context: Optional[str] = None  # the reply whose start has been trimmed
        self._fixed_lines: list[str] = []
        self._tight_lines: set[str] = set()
        self._readout: str | None = None

    async def setup(self, setup: FrameProcessorSetup):
        await super().setup(setup)
        self._use_uncompressed_audio()
        self._add_spare_synthesizer()

    def _use_uncompressed_audio(self) -> None:
        """Rebuild Pipecat's synthesizer without compressed transport (the
        setting only counts when the synthesizer is created)."""
        self._speech_config.set_property(PropertyId.SpeechServiceConnection_SynthEnableCompressedAudioTransmission, "false")
        self._speech_synthesizer = SpeechSynthesizer(speech_config=self._speech_config, audio_config=None)
        self._speech_synthesizer.synthesizing.connect(self._handle_synthesizing)
        self._speech_synthesizer.synthesis_completed.connect(self._handle_completed)
        self._speech_synthesizer.synthesis_canceled.connect(self._handle_canceled)
        self._speech_synthesizer.synthesis_word_boundary.connect(self._handle_word_boundary)

    def _add_spare_synthesizer(self) -> None:
        handlers = {
            "synthesizing": super()._handle_synthesizing,
            "word": super()._handle_word_boundary,
            "completed": super()._handle_completed,
        }
        spare = SpeechSynthesizer(speech_config=self._speech_config, audio_config=None)
        self._speech_synthesizer = PreparedSynthesizer(self._speech_synthesizer, spare, handlers, self.sample_rate)

    # ── Preparing ─────────────────────────────────────────────────────────────
    def keep_ready(self, lines: Iterable[str]) -> None:
        """Lines this call says word for word: synthesized once, as the call starts."""
        self._fixed_lines = [line.strip() for line in lines if line.strip()]

    def keep_tight(self, text: str) -> None:
        """Play `text` without Azure's trailing silence (a short acknowledgment)."""
        self._tight_lines.add(text.strip())

    def keep_readout(self, text: str) -> None:
        """Prepare this call's order summary without storing it across calls."""
        self._readout = text

    def prepare(self, text: str) -> None:
        """Have `text` synthesized in the background, to be played without delay."""
        if isinstance(self._speech_synthesizer, PreparedSynthesizer):
            try:
                self._speech_synthesizer.prepare(self._construct_ssml(text), private=text == self._readout)
            except Exception as e:  # only costs the latency it was meant to save
                logger.warning(f"{self}: preparing speech failed: {e}")

    async def cleanup(self):
        # SDK signals hold bound methods. Leaving them attached until Python
        # finalization can deadlock the SDK callback thread on a mid-reply hangup.
        try:
            await super().cleanup()
        finally:
            synth, self._speech_synthesizer = self._speech_synthesizer, None
            if synth is not None:
                await asyncio.to_thread(self._release_synthesizer, synth)

    @staticmethod
    def _release_synthesizer(synth: SpeechSynthesizer) -> None:
        if isinstance(synth, PreparedSynthesizer):
            synth.close()
            synth = synth.live
        try:
            synth.stop_speaking_async().get()
        except Exception as exc:
            logger.warning(f"Azure stop failed during cleanup: {type(exc).__name__}")
        finally:
            for signal in (synth.synthesizing, synth.synthesis_completed, synth.synthesis_canceled, synth.synthesis_word_boundary):
                signal.disconnect_all()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, ReplyCutFrame):
            await speak_held_text(self)
        await super().process_frame(frame, direction)

    # ── Warming ───────────────────────────────────────────────────────────────
    async def start(self, frame: StartFrame):
        await super().start(frame)
        self._warm_up()
        if self._readout:
            self.prepare(self._readout)
        for line in self._fixed_lines:
            self.prepare(line)

    def _warm_up(self) -> None:
        if self._speech_synthesizer is not None and self._warming is None:
            self._warming = self.create_task(self._warm(), name="azure_tts_warm_up")

    def _warm_up_ssml(self) -> str:
        return (
            f"<speak version='1.0' xml:lang='{self._settings.language}' xmlns='http://www.w3.org/2001/10/synthesis'>"
            f"<voice name='{self._settings.voice}'><break time='{WARM_UP_BREAK_MS}ms'/></voice></speak>"
        )

    async def _warm(self) -> None:
        self._warm_up_loop = asyncio.get_running_loop()
        self._warm_up_ended = asyncio.Event()
        self._muted = True
        started = time.perf_counter()
        try:
            self._speech_synthesizer.speak_ssml_async(self._warm_up_ssml())
            await asyncio.wait_for(self._warm_up_ended.wait(), WARM_UP_END_TIMEOUT_SECS)
        except TimeoutError:
            logger.warning(f"{self}: warm-up timed out")
            self._replace_synthesizer()
        except Exception as e:  # a failed warm-up only costs the latency it was meant to save
            logger.warning(f"{self}: warm-up failed: {e}")
        finally:
            self._muted = False
            self._warming = None
            if (secs := time.perf_counter() - started) > SLOW_WARM_UP_SECS:
                logger.info(f"{self}: warm-up took {secs:.1f} s")

    def _replace_synthesizer(self) -> None:
        # Detach the old callbacks before retrying so a late completion
        # cannot end the replacement stream.
        old = self._speech_synthesizer
        if old is None:
            return
        for signal in (old.synthesizing, old.synthesis_completed, old.synthesis_canceled, old.synthesis_word_boundary):
            signal.disconnect_all()
        try:
            old.stop_speaking_async()
        except Exception as exc:
            logger.warning(f"Azure stop failed during replacement: {type(exc).__name__}")
        self._use_uncompressed_audio()
        if isinstance(old, PreparedSynthesizer):
            # Replace only the live connection. Keep the spare and its pending clips.
            old.live = self._speech_synthesizer
            self._speech_synthesizer = old

    def _end_warm_up(self) -> None:
        """Called on Azure's thread when the warm-up's last event arrives."""
        if self._warm_up_loop is not None and self._warm_up_ended is not None:
            self._warm_up_loop.call_soon_threadsafe(self._warm_up_ended.set)

    async def _wait_for_warm_up(self, context_id: Optional[str] = None) -> None:
        warming = self._warming
        if warming is None:
            return
        # asyncio.wait, not `await task`: cancelling a reply mustn't cancel the warm-up.
        while not (await asyncio.wait({warming}, timeout=WARM_UP_KEEPALIVE_SECS))[0]:
            if context_id:
                self._refresh_audio_context(context_id)

    # ── Synthesis ─────────────────────────────────────────────────────────────
    def _construct_ssml(self, text: str) -> str:
        ssml = super()._construct_ssml(text)
        # Swara starts with 50 ms of silence. Ask Azure to shorten only the
        # initial padding so its word boundaries stay aligned with the PCM.
        # Leave the spacing between streamed sentences and other voices alone.
        if self._settings.voice != "hi-IN-SwaraNeural" or self._current_sentence_base_offset:
            return ssml
        return ssml.replace(
            "<mstts:silence ",
            "<mstts:silence type='Leading-exact' value='5ms' /><mstts:silence ",
            1,
        )

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        await self._wait_for_warm_up(context_id)
        self._synthesizing = True
        opening = context_id != self._trimmed_context  # the reply's first clip
        # Only a reply's first clip: between its sentences the pause belongs.
        lead: Optional[_LeadingSilence] = None
        try:
            # A late completion after barge-in can leave the next request
            # with no frames at all. Only retry an entirely empty stream.
            # Never repeat even a partial reply or retry a provider error.
            for attempt in range(2):
                received = False
                stream = super().run_tts(text, context_id)
                lead = None
                tight, tail = text.strip() in self._tight_lines, None
                while True:
                    try:
                        frame = await asyncio.wait_for(anext(stream, None), AUDIO_IDLE_TIMEOUT_SECS)
                    except TimeoutError:
                        self._replace_synthesizer()
                        if received:
                            yield ErrorFrame(error="Azure stalled after partial audio")
                            return
                        break
                    if frame is None:
                        if tail is not None and received and (rest := tail.finish()):
                            yield TTSAudioRawFrame(audio=rest, sample_rate=tail.sample_rate, num_channels=1, context_id=context_id)
                        break
                    if isinstance(frame, TTSAudioRawFrame) and context_id != self._trimmed_context:
                        lead = lead or _LeadingSilence(frame.sample_rate)
                        frame.audio = lead.feed(frame.audio)
                        if not frame.audio:
                            continue
                        frame.num_frames = len(frame.audio) // 2
                        if lead.done:
                            self._trimmed_context = context_id
                    if isinstance(frame, TTSAudioRawFrame) and tight:
                        tail = tail or _TrailingSilence(frame.sample_rate)
                        frame.audio = tail.feed(frame.audio)
                        if not frame.audio:
                            continue
                        frame.num_frames = len(frame.audio) // 2
                    received = True
                    yield frame
                    if isinstance(frame, ErrorFrame):
                        return
                if received or not text.strip() or self._speech_synthesizer is None:
                    if received and opening and len(text.split()) <= REMEMBER_MAX_WORDS:
                        self.prepare(text)
                    return
                if attempt == 0:
                    logger.warning("Azure returned no audio, retrying once")
                    self._refresh_audio_context(context_id)
            yield ErrorFrame(error="Azure returned no audio after two attempts")
        finally:
            self._synthesizing = False
            if isinstance(self._speech_synthesizer, PreparedSynthesizer):
                self._speech_synthesizer.detach()
            if lead is not None and lead.done:
                # Word times count from the start of Azure's audio; the next sentence's
                # are offset by what was played, which is that much shorter.
                self._cumulative_audio_offset = max(self._cumulative_audio_offset - lead.dropped_secs, 0.0)

    async def _handle_interruption(self, frame: InterruptionFrame, direction: FrameDirection):
        synth = self._speech_synthesizer
        # A prepared clip is only played back: the live connection has nothing to stop.
        playing_clip = isinstance(synth, PreparedSynthesizer) and synth.detach()
        # Stop playback without waiting for the SDK's network stop acknowledgement.
        active = self._synthesizing and not playing_clip
        await super(AzureTTSService, self)._handle_interruption(frame, direction)
        await self.stop_all_metrics()
        if active:
            self._replace_synthesizer()
        self._reset_state()
        for queue in (self._audio_queue, self._word_boundary_queue):
            while not queue.empty():
                queue.get_nowait()
                queue.task_done()

        if active:
            self._warm_up()

    # ── Azure's callbacks, ignored while warming ──────────────────────────────
    def _handle_synthesizing(self, evt):
        if not self._muted:
            super()._handle_synthesizing(evt)

    def _handle_word_boundary(self, evt):
        if not self._muted:
            super()._handle_word_boundary(evt)

    def _handle_completed(self, evt):
        if self._muted:
            self._end_warm_up()
        else:
            super()._handle_completed(evt)

    def _handle_canceled(self, evt):
        if self._muted:
            self._end_warm_up()
        else:
            super()._handle_canceled(evt)
