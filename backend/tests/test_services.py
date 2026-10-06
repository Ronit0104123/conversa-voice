"""Services construct with the configured cloud models (no network needed)."""
import pytest
from pipecat.processors.aggregators.llm_context import LLMContext

import app.config as config
from app.agent.prompts import build_system_prompt
from app.agent.tools import ALL_TOOLS
from app.mock.llm import MockLLMService
from app.services import build_services


@pytest.fixture
def no_ollama(monkeypatch):
    monkeypatch.setattr(config, "ollama_available", lambda: False)


def test_mock_fallback_without_keys(no_ollama):
    svc = build_services("prompt")
    assert svc.llm_is_mock and svc.stt_name == "mock" and svc.tts_name == "mock"


def test_free_stack_with_deepgram_key_and_ollama(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")
    monkeypatch.setattr(config, "ollama_available", lambda: True)
    svc = build_services(build_system_prompt())
    assert type(svc.stt).__name__ == "DeepgramFluxSTTService" and svc.stt_owns_turns
    assert type(svc.llm).__name__ == "OLLamaLLMService"
    assert type(svc.tts).__name__ == "DeepgramFluxTTSService"
    assert svc.llm_model == "gpt-oss:120b-cloud"


@pytest.mark.parametrize(
    "llm,tts,env,llm_cls,tts_cls",
    [
        ("groq", "deepgram", "GROQ_API_KEY", "GroqLLMService", "DeepgramTTSService"),
        ("anthropic", "cartesia", "ANTHROPIC_API_KEY", "AnthropicLLMService", "CartesiaTTSService"),
        ("groq", "sarvam", "SARVAM_API_KEY", "GroqLLMService", "SarvamTTSService"),
    ],
)
def test_alternate_providers(monkeypatch, llm, tts, env, llm_cls, tts_cls):
    monkeypatch.setenv("LLM_PROVIDER", llm)
    monkeypatch.setenv("TTS_PROVIDER", tts)
    for k in (env, "DEEPGRAM_API_KEY", "CARTESIA_API_KEY", "GROQ_API_KEY"):
        monkeypatch.setenv(k, "test-key")
    svc = build_services("prompt")
    assert type(svc.llm).__name__ == llm_cls
    assert type(svc.tts).__name__ == tts_cls


def test_tool_schemas_build():
    ctx = LLMContext(tools=ALL_TOOLS)
    names = {t.name for t in ctx.tools.standard_tools}
    assert {"verify_patient", "check_availability", "book_appointment", "end_call"} <= names
    check = next(t for t in ctx.tools.standard_tools if t.name == "check_availability")
    assert check.required == ["visit_type"]


def test_mock_llm_script():
    llm = MockLLMService()
    assert "help" in llm._reply(None)[0].lower()
    reply, card = llm._reply("Yes, the first one works.")
    assert card and card["kind"] == "booked"


def test_india_preset(monkeypatch):
    monkeypatch.setenv("STT_PROVIDER", "sarvam")
    monkeypatch.setenv("TTS_PROVIDER", "sarvam")
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    svc = build_services("prompt")
    assert type(svc.stt).__name__ == "SarvamRealtimeSTTService" and not svc.stt_owns_turns
    assert type(svc.tts).__name__ == "SarvamTTSService"
