import asyncio
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app import llm
from app.api import evals as evals_api
from app.api.main import app
from app.core.store import init_db
from app.evals.store import EvalRunRepo

pytestmark = pytest.mark.db


async def scripted(messages, **kwargs) -> llm.ChatResult:
    """The caller says one thing and hangs up; the agent always agrees."""
    if "role-playing" in messages[0]["content"]:
        spoke = sum(m["role"] == "assistant" for m in messages)
        return llm.ChatResult(message={"content": "haan ji" if spoke <= 1 else "[HANGUP]"}, latency_ms=1)
    return llm.ChatResult(message={"content": "ठीक है।"}, latency_ms=50)


def suite_yaml(agent_id: str) -> str:
    return f"""suite: smoke
agent_id: {agent_id}
runs: 1
scenarios:
  - id: polite
    caller: You agree.
    expect: {{never_says: ['paris']}}
  - id: strict
    caller: You agree.
    expect: {{never_says: ['ठीक']}}
"""


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.setattr(evals_api, "chat_fn", scripted)
    monkeypatch.setattr(evals_api, "llm_ready", lambda: True)
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def _agent(client, **body) -> str:
    r = await client.post("/api/agents", json={"name": f"Agent {uuid.uuid4().hex[:6]}", **body})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _finish() -> None:
    await asyncio.gather(*list(evals_api._tasks))


async def test_template_agents_start_with_its_suite(client):
    agent_id = await _agent(client, template_id="cod_confirmation")
    r = (await client.get(f"/api/agents/{agent_id}/evals")).json()
    assert r["suite"]["suite"] == "cod_confirmation"
    assert f"agent_id: {agent_id}" in r["suite"]["yaml"] and "template:" not in r["suite"]["yaml"]
    assert "off_topic_questions" in [s["id"] for s in r["suite"]["scenarios"]]
    assert "cod_confirmation" in r["templates"] and r["runs"] == [] and r["llm_ready"]

    blank = await _agent(client)
    assert (await client.get(f"/api/agents/{blank}/evals")).json()["suite"] is None
    r = await client.post(f"/api/agents/{blank}/evals/suite/import", json={"template": "lead_qualification"})
    assert r.status_code == 200 and r.json()["suite"] == "lead_qualification"
    r = await client.post(f"/api/agents/{blank}/evals/suite/import", json={"template": "nope"})
    assert r.status_code == 404


async def test_suite_edits_are_validated(client):
    agent_id = await _agent(client)
    path = f"/api/agents/{agent_id}/evals/suite"
    assert (await client.put(path, json={"yaml": "suite: [unclosed"})).status_code == 422
    r = await client.put(path, json={"yaml": suite_yaml("someone-else")})
    assert r.status_code == 422 and agent_id in r.json()["detail"]
    r = await client.put(path, json={"yaml": suite_yaml(agent_id).replace("runs: 1", "runs: 99")})
    assert r.status_code == 422
    r = await client.put(path, json={"yaml": suite_yaml(agent_id)})
    assert r.status_code == 200 and [s["id"] for s in r.json()["scenarios"]] == ["polite", "strict"]


async def test_a_run_records_progress_and_the_report(client):
    agent_id = await _agent(client, template_id="cod_confirmation")
    await client.put(f"/api/agents/{agent_id}/evals/suite", json={"yaml": suite_yaml(agent_id)})

    r = await client.post(f"/api/agents/{agent_id}/evals/runs", json={"runs": 1})
    assert r.status_code == 202, r.text
    run = r.json()
    assert run["status"] == "running" and run["progress"]["total"] == 2 and run["agent_version"] == 1
    again = await client.post(f"/api/agents/{agent_id}/evals/runs", json={})
    assert again.status_code == 409

    await _finish()
    done = (await client.get(f"/api/evals/runs/{run['id']}")).json()
    assert done["status"] == "done" and done["pass_rate"] == 0.5
    assert done["progress"] == {"done": 2, "passed": 1, "total": 2}
    by_id = {r["scenario"]: r for r in done["report"]["runs"]}
    assert by_id["polite"]["passed"] and not by_id["strict"]["passed"]
    assert any(line["text"] == "ठीक है।" for line in by_id["strict"]["transcript"])

    listed = (await client.get(f"/api/agents/{agent_id}/evals")).json()["runs"]
    assert [r["id"] for r in listed] == [run["id"]] and "runs" not in listed[0]["report"]


async def test_only_and_refusals(client, monkeypatch):
    agent_id = await _agent(client)
    path = f"/api/agents/{agent_id}/evals/runs"
    assert (await client.post(path, json={})).status_code == 409  # no suite yet
    await client.put(f"/api/agents/{agent_id}/evals/suite", json={"yaml": suite_yaml(agent_id)})
    assert (await client.post(path, json={"only": ["missing"]})).status_code == 422

    r = await client.post(path, json={"only": ["polite"], "runs": 2})
    assert r.json()["progress"]["total"] == 2
    await _finish()
    assert (await client.get(f"/api/evals/runs/{r.json()['id']}")).json()["pass_rate"] == 1.0

    monkeypatch.setattr(evals_api, "llm_ready", lambda: False)
    r = await client.post(path, json={})
    assert r.status_code == 409 and "OPENAI_API_KEY" in r.json()["detail"]


async def test_a_run_cut_short_by_a_restart_shows_as_interrupted(client):
    agent_id = await _agent(client)
    run_id = await EvalRunRepo.create(agent_id, 1, 3, kind="suite")
    assert (await client.get(f"/api/evals/runs/{run_id}")).json()["status"] == "interrupted"
    assert (await client.get("/api/evals/runs/nope")).status_code == 404
