"""
Turn-taking: map an agent's TurnTakingConfig onto Pipecat 1.12 strategies.

Pure (no I/O, nothing started): the runtime passes the result straight into
LLMUserAggregatorParams. Every strategy is built fresh per call because they
keep per-call state.

How the end of the caller's turn is decided (`end_of_turn`):
  smart_turn Pipecat Smart Turn v3 (the bundled ONNX model, or the agent's
             retrained one if it passed its benchmark, on the CPU) on VAD
             pauses, waiting at most `smart_turn_max_wait_secs` when it's unsure. The reply is generated speculatively from each
             VAD pause and held until the turn ends (app/agents/speculation.py).
  silence    end the turn after `silence_timeout_secs` without speech.
  auto       smart_turn (the STT doesn't decide turns).

Interruptions (barge-in):
  - interruptions_enabled=False: the caller's speech still starts a turn (it is
    heard and answered) but never cuts the agent off.
  - interruption_min_words >= 2: while the agent is talking, the caller must
    say that many words before it stops, except explicit stop commands and
    sustained, untranscribed order-call speech at the two-word setting. When the
    agent is silent, the start of speech can open a turn before ASR finishes.
"""
from __future__ import annotations

import asyncio
import time
from typing import Callable, List, Optional, Tuple

from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    BotStartedSpeakingFrame, BotStoppedSpeakingFrame, ErrorFrame, Frame, InputAudioRawFrame,
    InterimTranscriptionFrame, TranscriptionFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame,
)
from pipecat.turns.types import ProcessFrameResult
from pipecat.turns.user_mute import (
    BaseUserMuteStrategy,
    FunctionCallUserMuteStrategy,
    MuteUntilFirstBotCompleteUserMuteStrategy,
)
from pipecat.turns.user_start import (
    BaseUserTurnStartStrategy,
    MinWordsUserTurnStartStrategy,
    TranscriptionUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_stop import BaseUserTurnStopStrategy, SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from app.agent.dictation import complete_readback_confirmation, dictated_address, pause_for
from app.agent.order_replies import (
    bare_goodbye, complete_order_phrase, explicit_order_request, normalize, self_introduction, unfinished_thanks,
)
from app.agents.schema import TurnTakingConfig
from app.agents.speculation import OnSettled, SpeculativeSmartTurnStopStrategy, Veto, same_words

TurnParams = Tuple[Optional[UserTurnStrategies], List[BaseUserMuteStrategy], VADParams]


def effective_end_of_turn(cfg: TurnTakingConfig) -> str:
    """The end-of-turn mode actually used: smart_turn | silence."""
    return "smart_turn" if cfg.end_of_turn == "auto" else cfg.end_of_turn


def _min_words(cfg: TurnTakingConfig) -> int:
    """0/1 both mean "any speech interrupts"."""
    return cfg.interruption_min_words if cfg.interruption_min_words >= 2 else 0


class InterruptibleMinWords(MinWordsUserTurnStartStrategy):
    """A stand-alone stop command is intentional, even as a single word.

    Pipecat clears the aggregation for replies below the word threshold.
    Check before delegating so an initial "रुकिए" survives that reset.
    """

    UNTRANSCRIBED_OVERLAP_SECS = 0.42
    STOP_WORDS = frozenset({
        "stop", "wait", "pause", "रुकिए", "रुकिये", "रुको", "रुकें", "ठहरिए",
        "ruko", "rukiye", "ruk", "रुक", "रुकना", "ठहरो", "बस",
    })

    def __init__(self, *, order_call: bool = False, **kwargs):
        super().__init__(**kwargs)
        self._order_call = order_call
        self._overlap_secs: float | None = None

    async def process_frame(self, frame: Frame) -> ProcessFrameResult:
        if isinstance(frame, VADUserStartedSpeakingFrame):
            if not self._bot_speaking:
                # Start before interim/final transcripts arrive together. An
                # interruption on the interim can otherwise flush the final.
                await self.trigger_user_turn_started()
                return ProcessFrameResult.STOP
            if self._order_call and self._min_words == 2:
                self._overlap_secs = frame.start_secs
        elif isinstance(frame, (VADUserStoppedSpeakingFrame, BotStoppedSpeakingFrame)):
            self._overlap_secs = None
        elif isinstance(frame, InputAudioRawFrame) and self._overlap_secs is not None:
            # A sustained cut-in during a long order readout can precede
            # the first ASR result by over a second. Respect a recognized
            # backchannel and stricter agent word thresholds.
            self._overlap_secs += len(frame.audio) / (2 * frame.sample_rate * frame.num_channels)
            if self._overlap_secs >= self.UNTRANSCRIBED_OVERLAP_SECS:
                self._overlap_secs = None
                await self.trigger_user_turn_started()
                return ProcessFrameResult.STOP
        if isinstance(frame, (TranscriptionFrame, InterimTranscriptionFrame)):
            self._overlap_secs = None
            words = frame.text.casefold().split()
            if words and words[0].strip(",.!?।") in self.STOP_WORDS:
                await self.trigger_user_turn_started()
                return ProcessFrameResult.STOP
        return await super().process_frame(frame)


def _start_strategies(cfg: TurnTakingConfig, *, order_call: bool = False) -> List[BaseUserTurnStartStrategy]:
    interrupt = cfg.interruptions_enabled
    if n := _min_words(cfg):
        if interrupt:
            return [InterruptibleMinWords(min_words=n, order_call=order_call)]
        return [MinWordsUserTurnStartStrategy(min_words=n, enable_interruptions=False)]
    return [
        VADUserTurnStartStrategy(enable_interruptions=interrupt),
        TranscriptionUserTurnStartStrategy(enable_interruptions=interrupt),
    ]


OnJudged = Callable[[float], None]


class OrderTurnStopStrategy(SpeculativeSmartTurnStopStrategy):
    """Keep ASR segments together while a caller dictates an address."""

    def __init__(self, *, auto: bool = False, **kwargs):
        super().__init__(**kwargs)
        self._auto = auto
        self._parts: list[str] = []
        self._after_address = False
        self._silence_start: float | None = None
        self._pending_stop: asyncio.Task | None = None

    def _cancel_stop(self):
        if self._pending_stop is not None:
            self._pending_stop.cancel()
            self._pending_stop = None

    async def process_frame(self, frame: Frame):
        if isinstance(frame, (VADUserStartedSpeakingFrame, TranscriptionFrame)):
            self._cancel_stop()
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._silence_start = None
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._silence_start = time.monotonic() - frame.stop_secs
        elif isinstance(frame, TranscriptionFrame):
            self._parts.append(frame.text)
            # Even a one-syllable answer can arrive without a VAD event.
            # Count the fallback timer already spent waiting after the latest
            # transcript. Never infer a boundary for latency measurements.
            if self._auto and not self._vad_stopped and not self._vad_user_speaking:
                self._silence_start = time.monotonic()
        result = await super().process_frame(frame)
        if (self._auto and self._vad_user_speaking and not self._after_address
                and isinstance(frame, (InterimTranscriptionFrame, TranscriptionFrame))):
            # Only start inference. The ordinary final transcript, veto and
            # silence checks still gate playback and tool execution.
            heard = self._heard()
            if explicit_order_request(heard):
                await self._speculate()
            elif self._speculation and not same_words(self._speculation.text, heard):
                await self._withdraw()
        return result

    async def _maybe_trigger_user_turn_stopped(self):
        # Smart Turn sometimes calls the combined readback + confirmation
        # incomplete. Only use this hint after VAD silence and the full STT
        # wait, with a final transcript and no newer interim or resumed speech.
        if (self._auto and self._timeout_expired and self._vad_stopped
                and not self._vad_user_speaking and self._transcript_finalized):
            text = " ".join(self._parts)
            if self._after_address:
                if complete_readback_confirmation(text):
                    self._turn_complete = True
            elif complete_order_phrase(text):
                self._turn_complete = True
        await super()._maybe_trigger_user_turn_stopped()

    async def trigger_user_turn_stopped(self, *, enable_user_speaking_frames=None):
        if self._pending_stop is not None:
            return
        stop = super().trigger_user_turn_stopped
        quiet = time.monotonic() - self._silence_start if self._silence_start is not None else 0.0
        text = " ".join(self._parts)
        delay = pause_for(text, segments=len(self._parts), quiet=quiet, after_address=self._after_address)
        if self._auto and normalize(text) == "ठीक है":
            # Direct goodbyes have no model delay to absorb a short breath.
            # New speech cancels this pending stop just like an address pause.
            delay = max(delay, 1.05 - quiet)
        if self._auto and self_introduction(text):
            # The readout follows at once (order_replies.py). pause_for already holds
            # a bare introduction longer; this covers one ending in "…बताइए".
            delay = max(delay, 0.9 - quiet)
        if self._auto and (unfinished_thanks(text) or bare_goodbye(text)):
            delay = max(delay, 1.5 - quiet)
        if not delay:
            await stop(enable_user_speaking_frames=enable_user_speaking_frames)
            return

        async def finish():
            await asyncio.sleep(delay)
            self._pending_stop = None
            await stop(enable_user_speaking_frames=enable_user_speaking_frames)

        # Do not sleep on the audio processing path. Continued speech must
        # be able to cancel the pending end before inference starts.
        self._pending_stop = self.task_manager.create_task(finish(), "order_dictation_pause")

    async def handle_user_turn_stopped(self):
        self._cancel_stop()
        self._after_address = dictated_address(" ".join(self._parts))
        self._silence_start = None
        self._parts.clear()
        await super().handle_user_turn_stopped()

    async def cleanup(self):
        self._cancel_stop()
        await super().cleanup()


def _stop_strategies(
    mode: str,
    cfg: TurnTakingConfig,
    on_judged: Optional[OnJudged] = None,
    veto: Optional[Veto] = None,
    on_speculation: Optional[OnSettled] = None,
    order_call: bool = False,
) -> List[BaseUserTurnStopStrategy]:
    if mode == "silence":
        return [SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=cfg.silence_timeout_secs)]
    # Imported lazily: loading the module is cheap, but the analyzer loads its
    # ONNX model on construction, so only build it when it is used.
    from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams

    from app.agents.smart_turn import TimedSmartTurn
    from app.agents.turn_models import resolve

    analyzer = TimedSmartTurn(
        smart_turn_model_path=resolve(cfg.smart_turn_model),
        params=SmartTurnParams(stop_secs=cfg.smart_turn_max_wait_secs),
        on_judged=on_judged,
    )
    if order_call:
        return [OrderTurnStopStrategy(
            turn_analyzer=analyzer, auto=cfg.end_of_turn == "auto", veto=veto, on_settled=on_speculation,
        )]
    return [SpeculativeSmartTurnStopStrategy(turn_analyzer=analyzer, veto=veto, on_settled=on_speculation)]


def _turn_strategies(
    cfg: TurnTakingConfig,
    on_judged: Optional[OnJudged] = None,
    veto: Optional[Veto] = None,
    on_speculation: Optional[OnSettled] = None,
    order_call: bool = False,
) -> UserTurnStrategies:
    stop = _stop_strategies(effective_end_of_turn(cfg), cfg, on_judged, veto, on_speculation, order_call=order_call)
    return UserTurnStrategies(start=_start_strategies(cfg, order_call=order_call), stop=stop)


class MuteUntilGreetingPlays(BaseUserMuteStrategy):
    """People say "Hello?" as they pick up. Before the greeting's first sound
    (a cold TTS can take a second or two) the agent counts as silent, so that
    one word started a caller turn and cancelled the greeting: the agent never
    introduced itself. Muted until the greeting plays; then the usual rules
    apply, so the caller can still cut in. A greeting that fails or never
    starts releases the caller anyway."""

    MAX_WAIT_SECS = 5.0

    def __init__(self) -> None:
        super().__init__()
        self._since: Optional[float] = None
        self._released = False

    async def process_frame(self, frame: Frame) -> bool:
        await super().process_frame(frame)
        if self._released:
            return False
        now = time.monotonic()
        self._since = self._since or now
        if isinstance(frame, (BotStartedSpeakingFrame, ErrorFrame)) or now - self._since > self.MAX_WAIT_SECS:
            self._released = True
        return not self._released


def _mute_strategies(cfg: TurnTakingConfig, first_message: bool) -> List[BaseUserMuteStrategy]:
    mutes: List[BaseUserMuteStrategy] = []
    # Muting "until the first bot speech completes" would mute a user_first
    # call until the agent's first reply, so it only applies with a greeting.
    if cfg.mute_during_first_message and first_message:
        mutes.append(MuteUntilFirstBotCompleteUserMuteStrategy())
    elif first_message:
        mutes.append(MuteUntilGreetingPlays())
    if cfg.mute_during_tool_calls:
        mutes.append(FunctionCallUserMuteStrategy())
    return mutes


def build_turn_params(
    cfg: TurnTakingConfig,
    *,
    first_message: bool = True,
    on_judged: Optional[OnJudged] = None,
    veto: Optional[Veto] = None,
    on_speculation: Optional[OnSettled] = None,
    order_call: bool = False,
) -> TurnParams:
    """(user turn strategies, user mute strategies, VAD params) for one call.

    `first_message`: the agent speaks first (assistant_first with a message).
    `on_judged`: told the time.monotonic() of the end of the audio behind
    each Smart Turn verdict (CallRecord.note_judged).
    `veto`: true for caller text another processor answers without the LLM;
    no reply is speculated for it. `on_speculation`: kept | redone | withdrawn.
    The strategies are always explicit (never None), so the STT's own
    recommendation can't silently override the agent's settings.
    """
    vad = VADParams(confidence=cfg.vad_confidence, start_secs=cfg.vad_start_secs, stop_secs=cfg.vad_stop_secs)
    return _turn_strategies(cfg, on_judged, veto, on_speculation, order_call=order_call), _mute_strategies(cfg, first_message), vad
