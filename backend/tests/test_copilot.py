"""Copilot tool layer: every change validated, versioned and recorded."""
import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.catalog import build_catalog
from app.agents.schema import AgentConfig
from app.api.copilot import Toolbox, _diff, catalog_problems, deep_merge
from app.api.main import app
from app.core.store import init_db


def test_deep_merge_merges_objects_and_replaces_lists():
    base = {"tts": {"provider": "sarvam", "voice": "priya"}, "tools": [1, 2]}
    out = deep_merge(base, {"tts": {"voice": "ritu"}, "tools": [3]})
    assert out == {"tts": {"provider": "sarvam", "voice": "ritu"}, "tools": [3]}
    assert base["tts"]["voice"] == "priya"  # input untouched
    assert _diff(base, out) == ["tools", "tts.voice"]


def test_catalog_problems_catch_bad_models_and_voices():
    catalog = build_catalog()
    ok = AgentConfig()
    assert catalog_problems(ok, catalog) == []
    bad = AgentConfig.model_validate({"stt": {"provider": "sarvam", "model": "auto"}, "tts": {"provider": "sarvam", "voice": "nobody"}})
    problems = " ".join(catalog_problems(bad, catalog))
    assert "stt.model 'auto'" in problems and "tts.voice 'nobody'" in problems


@pytest.fixture
async def toolbox():
    await init_db()
    return Toolbox(None)


async def test_create_update_and_tools(toolbox):
    created = await toolbox.create_agent("Copilot test", "appointment_booking")
    agent_id = created["id"]
    assert toolbox.focus == agent_id

    result = await toolbox.update_agent(agent_id, {"turn_taking": {"interruption_min_words": 2}, "tts": {"voice": "ritu"}})
    assert result["ok"] and result["version"] == 2
    assert set(result["changed"]) == {"turn_taking.interruption_min_words", "tts.voice"}

    # Invalid changes are rejected with readable details, and nothing is saved.
    bad = await toolbox.update_agent(agent_id, {"stt": {"provider": "sarvam", "model": "auto"}})
    assert bad["error"] == "invalid config" and any("stt.model" in d for d in bad["details"])
    bad = await toolbox.update_agent(agent_id, {"turn_taking": {"eot_threshold": 5}})
    assert bad["error"] == "invalid config"
    assert (await toolbox.get_agent(agent_id))["version"] == 2

    # Re-setting the same value is a no-op, not a new version.
    assert "Nothing changed" in (await toolbox.update_agent(agent_id, {"tts": {"voice": "ritu"}}))["note"]

    added = await toolbox.add_webhook_tool(agent_id, "order_status", "Look up an order", "https://example.com/orders")
    assert "order_status" in added["tools"]
    assert "save_lead" in (await toolbox.add_demo_tools(agent_id, ["save_lead"]))["tools"]
    assert "order_status" not in (await toolbox.remove_webhook_tool(agent_id, "order_status"))["tools"]
    assert [a["type"] for a in toolbox.actions] == ["created", "updated", "updated", "updated", "updated"]


async def test_demo_agent_is_protected(toolbox):
    assert "error" in await toolbox.update_agent("demo", {"agent_name": "Hacked"})
    assert "error" in await toolbox.add_demo_tools("demo", ["save_lead"])


async def test_unknown_tool_and_bad_arguments(toolbox):
    assert "error" in await toolbox.call("drop_database", {})
    assert "error" in await toolbox.call("get_agent", {"wrong": 1})
    assert "error" in await toolbox.call("get_agent", {"agent_id": "missing"})


async def test_copilot_requires_admin(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    monkeypatch.setenv("PUBLIC_STUDIO", "1")  # even a public Studio can't use it anonymously
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/api/copilot", json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 401
