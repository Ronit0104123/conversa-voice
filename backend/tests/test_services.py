"""Services build from an agent's config (no network needed)."""
import pytest

from app.agents.schema import AgentConfig
from app.mock.llm import MockLLMService
from app.services import build_services, llm_settings, stt_settings, tts_settings


def agent(**kw) -> AgentConfig:
    return AgentConfig.model_validate(kw)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "test-key")


def test_mock_fallback_without_keys():
    svc = build_services(AgentConfig(), "prompt")
    assert svc.llm_is_mock and svc.stt_name == "mock" and svc.tts_name == "mock"
    stack = svc.record_stack()
    assert stack["mode"] == "mock" and stack["llm"] == "mock"
    assert stack["llm_requested"] == "openai" and stack["tts_requested"] == "azure"
    session = svc.session_stack()
    assert session["live"] is False and session["stt"]["configured_provider"] == "deepgram"


def test_live_mode_without_key_is_an_error(monkeypatch):
    monkeypatch.setenv("PROVIDER_MODE", "live")
    with pytest.raises(RuntimeError):
        build_services(AgentConfig(), "prompt")


def test_the_stack(keys, monkeypatch):
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)
    svc = build_services(AgentConfig(), "prompt")
    assert type(svc.stt).__name__ == "DeepgramSTTService"
    assert svc.stt._settings.model == "nova-3" and str(svc.stt._settings.language) == "hi"
    assert svc.stt._settings.endpointing is False and svc.stt._settings.interim_results is True
    assert svc.stt._ttfs_p99_latency == 0.35
    from pipecat.services.openai.llm import OpenAILLMService

    assert isinstance(svc.llm, OpenAILLMService)
    assert svc.llm._settings.extra["prompt_cache_key"]
    again = build_services(AgentConfig(), "another prompt")
    assert again.llm._client._client is svc.llm._client._client
    assert type(svc.tts).__name__ == "WarmAzureTTSService" and svc.tts._settings.language == "hi-IN"
    assert svc.tts._settings.voice == "hi-IN-SwaraNeural" and svc.tts._region == "centralindia"
    stack = svc.record_stack()
    assert stack["mode"] == "live" and stack["tts_voice"] == "hi-IN-SwaraNeural" and "llm_requested" not in stack
    monkeypatch.setenv("AZURE_SPEECH_REGION", "eastus")
    assert build_services(AgentConfig(), "prompt").tts._region == "eastus"


def test_agent_settings(keys):
    stt = stt_settings(agent(stt={"keyterms": ["Zivo", " "]}).stt)
    assert stt["keyterms"] == ["Zivo"] and stt["language"] == "hi"
    llm = llm_settings(agent(llm={"temperature": 0.3, "max_tokens": 120}).llm)
    assert llm["model"] == "gpt-4.1-mini" and llm["temperature"] == 0.3 and llm["max_tokens"] == 120
    tts = tts_settings(agent(tts={"voice": "hi-IN-MadhurNeural", "speed": 1.2}).tts)
    assert tts["voice"] == "hi-IN-MadhurNeural" and tts["speed"] == 1.2
    svc = build_services(agent(stt={"keyterms": ["Zivo"]}, llm={"temperature": 0.5}, tts={"voice": "hi-IN-MadhurNeural", "speed": 1.2}), "p")
    assert svc.stt._settings.keyterm == ["Zivo"]
    assert svc.llm._settings.temperature == 0.5
    assert svc.tts._settings.voice == "hi-IN-MadhurNeural" and svc.tts._settings.rate == "1.20"
    # No keyterms, no keyterm prompting (billed separately); default speed, no prosody.
    plain = build_services(AgentConfig(), "p")
    assert not plain.stt._settings.keyterm and not plain.tts._settings.rate


def test_older_configs_are_moved_onto_the_stack():
    cfg = agent(
        stt={"provider": "deepgram_flux", "model": "flux-general-en"},
        llm={"provider": "groq", "model": "openai/gpt-oss-120b", "reasoning_effort": "low"},
        tts={"provider": "deepgram", "voice": "aura-2-thalia-en", "speed": 1.3},
        turn_taking={"end_of_turn": "stt", "eot_threshold": 0.8},
    )
    assert (cfg.stt.provider, cfg.llm.provider, cfg.llm.model) == ("deepgram", "openai", "gpt-4.1-mini")
    assert (cfg.tts.provider, cfg.tts.voice, cfg.tts.speed) == ("azure", None, 1.0)
    assert cfg.turn_taking.end_of_turn == "auto"
    # Agents saved on Sarvam keep their speed and get an Azure voice of the
    # same gender, so the persona still matches.
    old = agent(stt={"provider": "sarvam", "keyterms": ["Zivo"]}, tts={"provider": "sarvam", "voice": "shubh", "speed": 1.1})
    assert (old.stt.provider, old.stt.keyterms) == ("deepgram", ["Zivo"])
    assert (old.tts.provider, old.tts.voice, old.tts.speed) == ("azure", "hi-IN-MadhurNeural", 1.1)
    assert agent(tts={"provider": "sarvam", "voice": "ritu"}).tts.voice == "hi-IN-SwaraNeural"


def test_missing_provider_package(monkeypatch, keys):
    """A Pipecat extra that isn't installed: mock in auto mode, error in live mode."""
    import app.services as services

    def missing(*_a, **_k):
        raise ImportError("No module named 'openai'")

    monkeypatch.setattr(services, "build_llm", missing)
    svc = build_services(AgentConfig(), "prompt")
    assert svc.llm_is_mock and svc.record_stack()["llm_requested"] == "openai"
    monkeypatch.setenv("LLM_MODE", "live")
    with pytest.raises(ImportError):
        build_services(AgentConfig(), "prompt")


async def test_prime_sends_one_token_of_the_real_prompt(keys):
    svc = build_services(AgentConfig(), "You are a receptionist.")
    seen = {}

    class _Stream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            if seen.get("item"):
                raise StopAsyncIteration
            seen["item"] = True
            return object()

        async def close(self):
            seen["closed"] = True

    async def create(**params):
        seen["params"] = params
        return _Stream()

    svc.llm._client.chat.completions.create = create
    await svc.llm.prime()
    params = seen["params"]
    assert params["model"] == "gpt-4.1-mini" and params["max_completion_tokens"] == 1
    assert params["messages"][0] == {"role": "system", "content": "You are a receptionist."}
    assert params["prompt_cache_key"] == svc.llm._settings.extra["prompt_cache_key"]
    assert seen["closed"] is True

    skipped = build_services(AgentConfig(), "  ")
    skipped.llm._client.chat.completions.create = create
    await skipped.llm.prime()
    assert seen["params"]["messages"][0]["content"] == "You are a receptionist."


def test_mock_llm_is_generic():
    llm = MockLLMService()
    assert "mock" in llm._reply(None).lower()
    assert "mock" in llm._reply("What can you do?").lower()
    assert "goodbye" in llm._reply("No, that's everything. Thanks!").lower()
