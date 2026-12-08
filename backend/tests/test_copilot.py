"""Copilot tool layer: every change validated, versioned and recorded."""
import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.catalog import build_catalog
from app.agents.schema import AgentConfig
from app.agents.repo import AgentRepo
from app.api import copilot as copilot_api
from app.api.copilot import Toolbox, _diff, catalog_problems, deep_merge, tools_for
from app.api.main import app
from app.core.store import CopilotChatRepo, init_db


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


@pytest.mark.db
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


@pytest.mark.db
async def test_demo_agent_is_protected(toolbox):
    assert "error" in await toolbox.update_agent("demo", {"agent_name": "Hacked"})
    assert "error" in await toolbox.add_demo_tools("demo", ["save_lead"])


@pytest.mark.db
async def test_unknown_tool_and_bad_arguments(toolbox):
    assert "error" in await toolbox.call("drop_database", {})
    assert "error" in await toolbox.call("get_agent", {"wrong": 1})
    assert "error" in await toolbox.call("get_agent", {"agent_id": "missing"})


@pytest.mark.db
async def test_copilot_requires_admin(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    monkeypatch.setenv("PUBLIC_STUDIO", "1")  # even a public Studio can't use it anonymously
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post("/api/copilot", json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 401


@pytest.mark.db
async def test_scoped_toolbox_stays_inside_the_open_agent(toolbox):
    mine = (await toolbox.create_agent("Scoped", "blank"))["id"]
    other = (await toolbox.create_agent("Someone else's", "blank"))["id"]
    scoped = Toolbox(mine)

    offered = {t["function"]["name"] for t in tools_for(mine)}
    assert not offered & {"create_agent", "list_agents", "list_templates"} and "update_agent" in offered

    for name, args in (
        ("create_agent", {"name": "x", "template_id": "blank"}),
        ("list_agents", {}),
        ("get_agent", {"agent_id": other}),
        ("update_agent", {"agent_id": other, "changes": {"agent_name": "Hacked"}}),
        ("add_demo_tools", {"agent_id": other, "tools": ["save_lead"]}),
    ):
        assert "error" in await scoped.call(name, args), name
    assert (await toolbox.get_agent(other))["version"] == 1

    # Its own agent works, with or without the id spelled out.
    assert (await scoped.call("get_agent", {}))["id"] == mine
    assert (await scoped.call("update_agent", {"agent_id": mine, "changes": {"agent_name": "Asha"}}))["ok"]
    assert "error" not in await scoped.call("get_catalog", {"stage": "tts"})
    assert {a["agent_id"] for a in scoped.actions} == {mine}


@pytest.mark.db
async def test_chat_is_saved_per_agent_and_cleared(toolbox, monkeypatch):
    mine = (await toolbox.create_agent("Remembered", "blank"))["id"]
    other = (await toolbox.create_agent("Separate", "blank"))["id"]
    seen = []

    async def fake_complete(_client, messages, tools):
        seen.append((messages, tools))
        return {"content": f"reply {len(seen)}"}

    monkeypatch.setattr(copilot_api, "_complete", fake_complete)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        ask = lambda text, agent_id=mine: c.post("/api/copilot", json={"agent_id": agent_id, "messages": [{"role": "user", "content": text}]})
        assert (await ask("make it friendlier")).json()["reply"] == "reply 1"
        assert (await ask("and shorter")).status_code == 200

        # The second request replayed the saved chat, and offered no way out of the agent.
        messages, tools = seen[1]
        assert [m["content"] for m in messages[1:]] == ["make it friendlier", "reply 1", "and shorter"]
        assert mine in messages[0]["content"] and "create_agent" not in {t["function"]["name"] for t in tools}

        saved = (await c.get(f"/api/agents/{mine}/copilot")).json()["messages"]
        assert [m["content"] for m in saved] == ["make it friendlier", "reply 1", "and shorter", "reply 2"]
        assert (await c.get(f"/api/agents/{other}/copilot")).json()["messages"] == []

        assert (await c.delete(f"/api/agents/{mine}/copilot")).json() == {"ok": True}
        assert (await c.get(f"/api/agents/{mine}/copilot")).json()["messages"] == []
        await ask("fresh start")
        assert [m["content"] for m in seen[2][0][1:]] == ["fresh start"]

        assert (await ask("hi", "no-such-agent")).status_code == 404

    # Deleting the agent takes its chat with it.
    await AgentRepo.delete(mine)
    assert await CopilotChatRepo.get(mine) == []


@pytest.mark.db
async def test_agent_built_without_one_open_inherits_the_conversation(toolbox, monkeypatch):
    replies = [
        {"tool_calls": [{"id": "1", "function": {"name": "create_agent", "arguments": '{"name": "Salon desk", "template_id": "blank"}'}}]},
        {"content": "Built it."},
    ]

    async def fake_complete(_client, _messages, _tools):
        return replies.pop(0)

    monkeypatch.setattr(copilot_api, "_complete", fake_complete)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        out = (await c.post("/api/copilot", json={"messages": [{"role": "user", "content": "a salon receptionist"}]})).json()
        saved = (await c.get(f"/api/agents/{out['agent_id']}/copilot")).json()["messages"]
    assert [m["content"] for m in saved] == ["a salon receptionist", "Built it."]
    assert saved[1]["actions"][0]["type"] == "created"
