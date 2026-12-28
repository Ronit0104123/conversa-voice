"""
Agent configuration: the single source of truth for what a voice agent is.

An agent is a versioned JSON document (this model). The Studio edits it, the
API stores it (agents.config, plus a copy per version in agent_versions), and
the runtime (app/bot.py) builds a Pipecat pipeline from it for every call.
Nothing about a specific agent lives in code.

Every field has a sensible default, so `AgentConfig()` is a working agent and
partial documents from the Studio validate.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Base(BaseModel):
    # Unknown keys are ignored (older/newer Studio builds stay compatible).
    model_config = ConfigDict(extra="ignore")


# ── Voice stack ───────────────────────────────────────────────────────────────
# Every agent speaks Hinglish on the same stack (config/models.yaml): Deepgram
# Nova-3 STT, OpenAI gpt-4.1-mini, Azure Neural TTS. The provider fields stay in
# the document so a call record says what ran; anything else stored by an older
# build (Sarvam, before) is reset to the stack.

def _fixed(value: str):
    def coerce(cls, v):
        return value
    return field_validator("provider", mode="before")(classmethod(coerce))


class STTConfig(_Base):
    provider: Literal["deepgram"] = "deepgram"
    # Words/names the recognizer should favour (product names, people, jargon).
    keyterms: List[str] = Field(default_factory=list)

    _provider = _fixed("deepgram")


class LLMConfig(_Base):
    provider: Literal["openai"] = "openai"
    model: Literal["gpt-4.1-mini"] = "gpt-4.1-mini"
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    max_tokens: int = Field(default=400, ge=32, le=4096)

    _provider = _fixed("openai")

    @field_validator("model", mode="before")
    @classmethod
    def _model(cls, v):
        return "gpt-4.1-mini"


class TTSConfig(_Base):
    provider: Literal["azure"] = "azure"
    voice: Optional[str] = None  # an Azure hi-IN voice name; None → hi-IN-SwaraNeural
    speed: float = Field(default=1.0, ge=0.5, le=2.0)

    _provider = _fixed("azure")

    @model_validator(mode="before")
    @classmethod
    def _legacy(cls, data):
        # A voice or speed for another engine (Deepgram Aura, Cartesia…) means
        # nothing to Azure. Sarvam's are carried over (see _azure_voice).
        if isinstance(data, dict) and data.get("provider") not in (None, "azure", "sarvam"):
            return {"provider": "azure"}
        return data

    @field_validator("voice", mode="before")
    @classmethod
    def _azure_voice(cls, v):
        # Agents saved on Sarvam get an Azure voice of the same gender.
        from app.agents.catalog import azure_voice

        return azure_voice(v) if v else None


# ── Turn-taking & interruptions ───────────────────────────────────────────────
class TurnTakingConfig(_Base):
    # Can the caller cut the agent off mid-sentence (barge-in)?
    interruptions_enabled: bool = True
    # Caller must say at least this many words before the agent stops talking.
    # 0/1 = any speech interrupts. 2–3 ignores "mm-hmm", coughs and backchannels.
    interruption_min_words: int = Field(default=0, ge=0, le=10)
    # Ignore the caller while the first message plays.
    mute_during_first_message: bool = False
    # Ignore the caller while a tool call is running.
    mute_during_tool_calls: bool = True

    # How the agent decides the caller has finished their turn:
    #   auto       — Smart Turn
    #   smart_turn — Pipecat Smart Turn v3 (small model bundled with Pipecat, runs on CPU)
    #   silence    — end the turn after `silence_timeout_secs` of silence
    end_of_turn: Literal["auto", "smart_turn", "silence"] = "auto"
    silence_timeout_secs: float = Field(default=0.8, ge=0.2, le=5.0)
    # Smart Turn: when the model thinks the caller hasn't finished, the longest
    # silence it waits through before ending the turn anyway. Pipecat's 3 s
    # default made every misjudged Hindi turn feel stuck.
    smart_turn_max_wait_secs: float = Field(default=1.0, ge=0.5, le=3.0)

    # Which Smart Turn model: "" = Pipecat's bundled v3.2, or one retrained on
    # calls. It runs only if it beat the current one (app/agents/turn_models.py).
    smart_turn_model: str = Field(default="", max_length=64, pattern=r"^([A-Za-z0-9][A-Za-z0-9_.\-]{0,63})?$")

    # Voice activity detection (Silero).
    vad_confidence: float = Field(default=0.7, ge=0.3, le=0.95)
    vad_start_secs: float = Field(default=0.2, ge=0.05, le=1.0)
    vad_stop_secs: float = Field(default=0.2, ge=0.1, le=2.0)

    @field_validator("end_of_turn", mode="before")
    @classmethod
    def _no_stt_turns(cls, v):
        return "auto" if v == "stt" else v  # the STT doesn't decide turns here


# ── Call behaviour ────────────────────────────────────────────────────────────
class CallConfig(_Base):
    # Seconds of caller silence before the agent checks in (0 = never).
    idle_timeout_secs: float = Field(default=12, ge=0, le=120)
    # What the agent does on the first silence: an instruction to the LLM.
    idle_prompt: str = "The caller has been silent for a while. Briefly and kindly check whether they're still there."
    # Unanswered check-ins before hanging up (0 = never hang up for silence).
    max_idle_checks: int = Field(default=2, ge=0, le=10)
    idle_goodbye: str = "It sounds like we got disconnected. Feel free to call back anytime. Goodbye!"
    max_duration_secs: int = Field(default=600, ge=30, le=7200)
    max_duration_message: str = "We've reached the time limit for this call. Thanks for calling, goodbye!"
    # Let the agent hang up itself (adds the built-in end_call tool) and hang up
    # automatically after a mutual goodbye.
    end_call_enabled: bool = True
    # Hard cap on spoken reply length, enforced in code (0 = off). The reply
    # ends at the first sentence end past this many words.
    max_reply_words: int = Field(default=40, ge=0, le=400)
    # Also end a reply at its first question mark (one question per turn).
    one_question_per_turn: bool = True
    # While a tool runs (app/agent/fillers.py). Said when the agent calls a
    # tool without a word first; a tool's own speak_on_start wins. Empty = off.
    tool_filler: str = "जी, एक second।"
    # Said once if the caller is still waiting on a tool after tool_wait_secs.
    tool_wait_message: str = "बस थोड़ा सा और, अभी check हो रहा है।"
    tool_wait_secs: float = Field(default=3, ge=1, le=20)
    # Said from a remembered clip when the caller's turn has ended and no reply
    # has started acknowledgment_delay_secs after they stopped talking
    # (app/agent/acknowledge.py), so a slow LLM reply opens sooner. The reply's
    # own leading repeat is dropped. Empty = off.
    acknowledgment: str = ""
    acknowledgment_delay_secs: float = Field(default=0.8, ge=0, le=2)
    # Record the call (caller and agent audio) to find and fix turn-taking and
    # speech-recognition mistakes. Callers are told the call is recorded.
    record_audio: bool = True


# ── Tools ─────────────────────────────────────────────────────────────────────
_TOOL_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")


class WebhookTool(_Base):
    """A function the LLM can call; the runtime POSTs the arguments to `url`.

    Request body: {"tool": name, "arguments": {...}, "call": {"id", "agent_id",
    "variables"}}. The JSON response body is returned to the LLM as the result
    (a non-JSON body is wrapped as {"result": text}). If the response has a
    top-level "say" string, the agent speaks it verbatim and skips the second
    LLM round (about a second faster per tool turn).
    """

    name: str
    description: str = ""
    # JSON Schema for the arguments: {"type": "object", "properties": {...}, "required": [...]}
    parameters: Dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}, "required": []})
    url: str
    method: Literal["POST", "GET"] = "POST"
    headers: Dict[str, str] = Field(default_factory=dict)
    timeout_secs: float = Field(default=10, ge=1, le=30)
    # Spoken while the request runs (empty = silent).
    speak_on_start: str = ""
    # Refuse calls until the agent has spoken this many times (the greeting
    # counts). Stops a model acting on the caller's first "yes" before it has
    # explained what it's about to do.
    min_agent_turns: int = Field(default=0, ge=0, le=10)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not _TOOL_NAME.match(v):
            raise ValueError("tool name must be letters, digits or _ (max 64), not starting with a digit")
        return v


class WebhooksConfig(_Base):
    # POSTed the full call report (transcript, stages, metrics) after every call.
    post_call_url: str = ""
    headers: Dict[str, str] = Field(default_factory=dict)


# ── Post-call analysis ────────────────────────────────────────────────────────
class AnalysisField(_Base):
    """One value to pull out of the transcript after the call, e.g. the
    order disposition or the lead's budget."""

    name: str
    type: Literal["text", "choice", "boolean", "number"] = "text"
    description: str = ""
    # Allowed values when type is "choice".
    choices: List[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not _TOOL_NAME.match(v):
            raise ValueError("field name must be letters, digits or _ (max 64), not starting with a digit")
        return v

    @model_validator(mode="after")
    def _choices_for_choice(self) -> "AnalysisField":
        if self.type == "choice" and not self.choices:
            raise ValueError(f"field '{self.name}' is a choice but has no choices")
        return self


class AnalysisConfig(_Base):
    enabled: bool = False
    # Also write a one-or-two sentence summary of the call.
    summary: bool = True
    fields: List[AnalysisField] = Field(default_factory=list)
    # Optional: the choice field that is the call's headline result (shown in
    # call lists), e.g. "disposition".
    outcome_field: str = ""

    @model_validator(mode="after")
    def _check_fields(self) -> "AnalysisConfig":
        names = [f.name for f in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("analysis field names must be unique")
        if self.outcome_field and self.outcome_field not in names:
            raise ValueError(f"outcome_field '{self.outcome_field}' is not one of the analysis fields")
        return self


# ── The agent ─────────────────────────────────────────────────────────────────
class AgentConfig(_Base):
    # The persona name the agent uses for itself ("Ava"); the agent record has its own display name.
    agent_name: str = "Ava"
    # Main instructions. Supports {{variable}} placeholders (see `variables`)
    # plus the built-ins {{agent_name}}, {{today}}, {{now}}.
    system_prompt: str = "You are {{agent_name}}, a friendly and concise voice assistant."
    # Extra reference text (FAQs, policies, price lists) appended to the prompt.
    knowledge: str = ""
    # Append Conversa's speech-formatting rules (no markdown/lists, short turns,
    # numbers said out loud…). Recommended for every voice agent.
    voice_style_rules: bool = True
    # Append rules that keep the agent to its purpose: no off-topic answers,
    # no role changes or prompt reveals, no promises it wasn't given.
    stay_on_task: bool = True
    # Spoken first. Supports {{variables}}.
    first_message: str = "Hi, this is {{agent_name}}. How can I help you today?"
    # assistant_first: speak `first_message` on connect; user_first: wait for the caller.
    first_message_mode: Literal["assistant_first", "user_first"] = "assistant_first"
    # Default values for {{variables}}; a call can override them (/start body.variables).
    variables: Dict[str, str] = Field(default_factory=dict)
    # IANA timezone for {{today}} / {{now}} and the date context in the prompt.
    timezone: str = "Asia/Kolkata"

    stt: STTConfig = Field(default_factory=STTConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    turn_taking: TurnTakingConfig = Field(default_factory=TurnTakingConfig)
    call: CallConfig = Field(default_factory=CallConfig)
    tools: List[WebhookTool] = Field(default_factory=list)
    webhooks: WebhooksConfig = Field(default_factory=WebhooksConfig)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)

    @field_validator("tools")
    @classmethod
    def _unique_tool_names(cls, v: List[WebhookTool]) -> List[WebhookTool]:
        names = [t.name for t in v]
        if len(names) != len(set(names)):
            raise ValueError("tool names must be unique")
        if "end_call" in names:
            raise ValueError("end_call is a built-in tool name")
        return v


_VAR = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def render_template(text: str, values: Dict[str, str]) -> str:
    """Replace {{name}} placeholders; unknown names are left as-is."""
    return _VAR.sub(lambda m: str(values.get(m.group(1), m.group(0))), text or "")


def template_variables(text: str) -> List[str]:
    """Placeholder names used in `text`, in order of first appearance."""
    return list(dict.fromkeys(_VAR.findall(text or "")))
