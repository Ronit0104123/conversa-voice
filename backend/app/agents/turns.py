"""
Turn-taking: map an agent's TurnTakingConfig onto Pipecat 1.12 strategies.

Pure (no I/O, nothing started): the runtime passes the result straight into
LLMUserAggregatorParams. Every strategy is built fresh per call because they
keep per-call state.

How the end of the caller's turn is decided (`end_of_turn`):
  stt        the STT's own end-of-turn model (Deepgram Flux). Flux proposes
             turn start/stop; External* strategies resolve the proposals.
  smart_turn Pipecat Smart Turn v3 (bundled ONNX model, CPU) on VAD pauses.
  silence    end the turn after `silence_timeout_secs` without speech.
  auto       stt when the STT owns turn detection, else smart_turn.

Interruptions (barge-in):
  - interruptions_enabled=False: the caller's speech still starts a turn (it is
    heard and answered) but never cuts the agent off.
  - interruption_min_words >= 2: while the agent is talking, the caller must
    say that many words before it stops (filters "mm-hmm", coughs). When the
    agent is silent, one word starts a turn (Pipecat's MinWords behaviour).

Known limitation, Flux + min words: Flux sends no interim transcripts, only the
final one at its end of turn, so word counting can only happen then. The agent
is therefore interrupted when the caller finishes a ≥ N-word sentence rather
than mid-sentence; backchannels still never interrupt. Turn detection itself is
unchanged (Flux decides it).
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from pipecat.audio.vad.vad_analyzer import VADParams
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
    ExternalUserTurnStopStrategy,
    SpeechTimeoutUserTurnStopStrategy,
    TurnAnalyzerUserTurnStopStrategy,
)
from pipecat.turns.user_turn_strategies import ExternalUserTurnStrategies, UserTurnStrategies

from app.agents.schema import TurnTakingConfig

TurnParams = Tuple[Optional[UserTurnStrategies], List[BaseUserMuteStrategy], VADParams]


def effective_end_of_turn(cfg: TurnTakingConfig, stt_owns_turns: bool) -> str:
    """The end-of-turn mode actually used: stt | smart_turn | silence."""
    mode = cfg.end_of_turn
    if mode == "auto":
        return "stt" if stt_owns_turns else "smart_turn"
    if mode == "stt" and not stt_owns_turns:
        return "smart_turn"  # only Flux detects turns itself
    return mode


def _min_words(cfg: TurnTakingConfig) -> int:
    """0/1 both mean "any speech interrupts"."""
    return cfg.interruption_min_words if cfg.interruption_min_words >= 2 else 0


def _start_strategies(cfg: TurnTakingConfig) -> List[BaseUserTurnStartStrategy]:
    interrupt = cfg.interruptions_enabled
    if n := _min_words(cfg):
        return [MinWordsUserTurnStartStrategy(min_words=n, enable_interruptions=interrupt)]
    return [
        VADUserTurnStartStrategy(enable_interruptions=interrupt),
        TranscriptionUserTurnStartStrategy(enable_interruptions=interrupt),
    ]


def _stop_strategies(mode: str, cfg: TurnTakingConfig) -> List[BaseUserTurnStopStrategy]:
    if mode == "silence":
        return [SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=cfg.silence_timeout_secs)]
    # Imported lazily: loading the module is cheap, but the analyzer loads its
    # ONNX model on construction, so only build it when it is used.
    from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

    return [TurnAnalyzerUserTurnStopStrategy(turn_analyzer=LocalSmartTurnAnalyzerV3())]


def _turn_strategies(cfg: TurnTakingConfig, stt_owns_turns: bool) -> UserTurnStrategies:
    mode = effective_end_of_turn(cfg, stt_owns_turns)
    if mode == "stt":
        if n := _min_words(cfg):
            # Flux still decides when the turn ends; only the start (and so the
            # interruption) waits for enough words. See the module docstring.
            return UserTurnStrategies(
                start=[MinWordsUserTurnStartStrategy(min_words=n, enable_interruptions=cfg.interruptions_enabled)],
                stop=[ExternalUserTurnStopStrategy()],
            )
        return ExternalUserTurnStrategies(enable_interruptions=cfg.interruptions_enabled)
    return UserTurnStrategies(start=_start_strategies(cfg), stop=_stop_strategies(mode, cfg))


def _mute_strategies(cfg: TurnTakingConfig, first_message: bool) -> List[BaseUserMuteStrategy]:
    mutes: List[BaseUserMuteStrategy] = []
    # Muting "until the first bot speech completes" would mute a user_first
    # call until the agent's first reply, so it only applies with a greeting.
    if cfg.mute_during_first_message and first_message:
        mutes.append(MuteUntilFirstBotCompleteUserMuteStrategy())
    if cfg.mute_during_tool_calls:
        mutes.append(FunctionCallUserMuteStrategy())
    return mutes


def build_turn_params(cfg: TurnTakingConfig, stt_owns_turns: bool, *, first_message: bool = True) -> TurnParams:
    """(user turn strategies, user mute strategies, VAD params) for one call.

    `stt_owns_turns`: the STT detects end of turn itself (Deepgram Flux).
    `first_message`: the agent speaks first (assistant_first with a message).
    The strategies are always explicit (never None), so the STT's own
    recommendation can't silently override the agent's settings.
    """
    vad = VADParams(confidence=cfg.vad_confidence, start_secs=cfg.vad_start_secs, stop_secs=cfg.vad_stop_secs)
    return _turn_strategies(cfg, stt_owns_turns), _mute_strategies(cfg, first_message), vad
