import asyncio
import uuid

import pytest

from app.agents.repo import AgentRepo, clean_phone_numbers, phone_key
from app.agents.schema import AgentConfig, LLMConfig
from app.agents.templates import DEMO_AGENT_ID, TEMPLATES, get_template
from app.core.store import init_db

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
async def db():
    await init_db()


def _number() -> str:
    return f"98{uuid.uuid4().int % 10**8:08d}"


async def test_demo_agent_is_seeded():
    demo = await AgentRepo.get(DEMO_AGENT_ID)
    assert demo is not None
    assert demo.name == "Conversa demo" and demo.is_public and not demo.archived
    assert demo.config.agent_name == "Ava"
    assert demo.config.stt.provider == "deepgram_flux"
    assert demo.config.llm.provider == "ollama" and demo.config.llm.model == "gpt-oss:120b-cloud"
    assert demo.config.tts.provider == "sarvam" and demo.config.tts.voice == "priya"
    assert demo.version in [v["version"] for v in await AgentRepo.versions(DEMO_AGENT_ID)]


async def test_create_get_and_versions():
    config = get_template("customer_support")["config"]
    agent = await AgentRepo.create("Support", "Help desk", config=config, phone_numbers=[" +1 415 555 0101 ", ""])
    assert len(agent.id) == 32 and agent.version == 1
    assert agent.phone_numbers == ["+1 415 555 0101"]
    fetched = await AgentRepo.get(agent.id)
    assert fetched.config == config and fetched.description == "Help desk"
    assert [v["version"] for v in await AgentRepo.versions(agent.id)] == [1]
    assert await AgentRepo.get_version(agent.id, 1) == config
    assert await AgentRepo.get("missing") is None


async def test_create_with_explicit_id_and_defaults():
    agent_id = f"slug-{uuid.uuid4().hex[:8]}"
    agent = await AgentRepo.create("Slugged", agent_id=agent_id)
    assert agent.id == agent_id and agent.config == AgentConfig() and agent.is_public is False
    with pytest.raises(Exception):
        await AgentRepo.create("Again", agent_id=agent_id)
    assert [v["version"] for v in await AgentRepo.versions(agent_id)] == [1]


async def test_update_bumps_version_only_on_config_change():
    agent = await AgentRepo.create("Bot")
    same = await AgentRepo.update(agent.id, name="Bot 2", config=AgentConfig())
    assert same.version == 1 and same.name == "Bot 2"
    assert same.updated_at >= agent.updated_at

    changed = AgentConfig(llm=LLMConfig(provider="groq"))
    updated = await AgentRepo.update(agent.id, config=changed)
    assert updated.version == 2 and updated.config.llm.provider == "groq"
    assert [v["version"] for v in await AgentRepo.versions(agent.id)] == [2, 1]
    assert (await AgentRepo.get_version(agent.id, 1)).llm.provider == "ollama"
    assert (await AgentRepo.get_version(agent.id, 2)).llm.provider == "groq"
    assert await AgentRepo.get_version(agent.id, 3) is None
    assert await AgentRepo.update("missing", name="x") is None


async def test_concurrent_saves_get_distinct_versions():
    agent = await AgentRepo.create("Busy")
    configs = [AgentConfig(agent_name=f"Name {i}") for i in range(4)]
    results = await asyncio.gather(*(AgentRepo.update(agent.id, config=c) for c in configs))
    assert sorted(r.version for r in results) == [2, 3, 4, 5]
    assert [v["version"] for v in await AgentRepo.versions(agent.id)] == [5, 4, 3, 2, 1]


async def test_by_phone_number_matches_last_ten_digits():
    digits = _number()
    agent = await AgentRepo.create("Phone", phone_numbers=[f"+91 {digits[:5]} {digits[5:]}"])
    for dialled in (f"+91{digits}", f"0{digits}", digits, f"91-{digits[:5]}-{digits[5:]}"):
        found = await AgentRepo.by_phone_number(dialled)
        assert found is not None and found.id == agent.id, dialled
    assert await AgentRepo.by_phone_number(_number()) is None
    assert await AgentRepo.by_phone_number("") is None

    await AgentRepo.update(agent.id, archived=True)
    assert await AgentRepo.by_phone_number(digits) is None


async def test_list_and_archive():
    agent = await AgentRepo.create("Archivable")
    assert agent.id in {a.id for a in await AgentRepo.list()}
    archived = await AgentRepo.update(agent.id, archived=True)
    assert archived.archived
    assert agent.id not in {a.id for a in await AgentRepo.list()}
    assert agent.id in {a.id for a in await AgentRepo.list(include_archived=True)}
    assert (await AgentRepo.get(agent.id)).archived  # get includes archived


async def test_delete_removes_agent_and_versions():
    agent = await AgentRepo.create("Doomed")
    await AgentRepo.update(agent.id, config=AgentConfig(agent_name="X"))
    assert await AgentRepo.delete(agent.id) is True
    assert await AgentRepo.get(agent.id) is None
    assert await AgentRepo.versions(agent.id) == []
    assert await AgentRepo.delete(agent.id) is False


def test_phone_helpers():
    assert phone_key("+1 (415) 555-0101") == "4155550101"
    assert phone_key("12345") == "12345"
    assert clean_phone_numbers(["+14155550101", "415 555 0101", " ", "x"]) == ["+14155550101"]


def test_templates_are_valid_and_isolated():
    assert len(TEMPLATES) == 6
    copy = get_template("lead_qualification")
    copy["config"].agent_name = "Changed"
    assert get_template("lead_qualification")["config"].agent_name == "Sam"
    assert get_template("nope") is None
