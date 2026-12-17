"""
Turn-taking: map an agent's TurnTakingConfig onto Pipecat 1.12 strategies.

Pure (no I/O, nothing started): the runtime passes the result straight into
LLMUserAggregatorParams. Every strategy is built fresh per call because they
keep per-call state.

How the end of the caller's turn is decided (`end_of_turn`):
  smart_turn Pipecat Smart Turn v3 (the bundled ONNX model, on the CPU) on
             VAD pauses, waiting at most `smart_turn_max_wait_secs` when
             it's unsure.
  silence    end the turn after `silence_timeout_secs` without speech.
  auto       smart_turn (the STT doesn't decide turns).

Interruptions (barge-in):
  - interruptions_enabled=False: the caller's speech still starts a turn (it is
    heard and answered) but never cuts the agent off.
  - interruption_min_words >= 2: while the agent is talking, the caller must
    say that many words before it stops, except explicit stop commands. When the
    agent is silent, one word starts a turn (Pipecat's MinWords behaviour).
"""
from __future__ import annotations

import time
from typing import Callable, List, Optional, Tuple

from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import BotStartedSpeakingFrame, ErrorFrame, Frame, InterimTranscriptionFrame, TranscriptionFrame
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
from pipecat.turns.user_stop import (
    BaseUserTurnStopStrategy,
    SpeechTimeoutUserTurnStopStrategy,
)
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from app.agents.schema import TurnTakingConfig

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

    STOP_WORDS = frozenset({"stop", "wait", "रुकिए", "रुकिये", "रुको", "रुकें", "ठहरिए", "ruko", "rukiye"})

    async def process_frame(self, frame: Frame) -> ProcessFrameResult:
        if isinstance(frame, (TranscriptionFrame, InterimTranscriptionFrame)):
            if frame.text.strip(" \t\r\n,.!?।").casefold() in self.STOP_WORDS:
                await self.trigger_user_turn_started()
                return ProcessFrameResult.STOP
        return await super().process_frame(frame)


def _start_strategies(cfg: TurnTakingConfig) -> List[BaseUserTurnStartStrategy]:
    interrupt = cfg.interruptions_enabled
    if n := _min_words(cfg):
        strategy = InterruptibleMinWords if interrupt else MinWordsUserTurnStartStrategy
        return [strategy(min_words=n, enable_interruptions=interrupt)]
    return [
        VADUserTurnStartStrategy(enable_interruptions=interrupt),
        TranscriptionUserTurnStartStrategy(enable_interruptions=interrupt),
    ]


OnJudged = Callable[[float], None]


def _stop_strategies(mode: str, cfg: TurnTakingConfig, on_judged: Optional[OnJudged] = None) -> List[BaseUserTurnStopStrategy]:
    if mode == "silence":
        return [SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=cfg.silence_timeout_secs)]
    # Imported lazily: loading the module is cheap, but the analyzer loads its
    # ONNX model on construction, so only build it when it is used.
    from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams

    from app.agents.early_turn import EarlyReplyTurnStop
    from app.agents.smart_turn import TimedSmartTurn

    analyzer = TimedSmartTurn(
        params=SmartTurnParams(stop_secs=cfg.smart_turn_max_wait_secs),
        on_judged=on_judged,
    )
    # The early reply is held until this turn actually ends, so the timer has
    # to outlive the longest silence Smart Turn is willing to wait through.
    return [EarlyReplyTurnStop(turn_analyzer=analyzer, speculation_timeout=cfg.smart_turn_max_wait_secs + 2.0)]


def _turn_strategies(cfg: TurnTakingConfig, on_judged: Optional[OnJudged] = None) -> UserTurnStrategies:
    return UserTurnStrategies(start=_start_strategies(cfg), stop=_stop_strategies(effective_end_of_turn(cfg), cfg, on_judged))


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


def build_turn_params(cfg: TurnTakingConfig, *, first_message: bool = True, on_judged: Optional[OnJudged] = None) -> TurnParams:
    """(user turn strategies, user mute strategies, VAD params) for one call.

    `first_message`: the agent speaks first (assistant_first with a message).
    `on_judged`: told the time.monotonic() of the end of the audio behind
    each Smart Turn verdict (CallRecord.note_judged).
    The strategies are always explicit (never None), so the STT's own
    recommendation can't silently override the agent's settings.
    """
    vad = VADParams(confidence=cfg.vad_confidence, start_secs=cfg.vad_start_secs, stop_secs=cfg.vad_stop_secs)
    return _turn_strategies(cfg, on_judged), _mute_strategies(cfg, first_message), vad
