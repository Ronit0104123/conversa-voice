import asyncio
import json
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


def _held(monkeypatch, chat) -> asyncio.Event:
    """Run `chat` as the LLM, answering nothing until the event is set. A run is
    in the background, and with an instant LLM it can finish, or move to its
    next phase, before the test has looked at it."""
    release = asyncio.Event()

    async def held(messages, **kwargs) -> llm.ChatResult:
        await release.wait()
        return await chat(messages, **kwargs)

    monkeypatch.setattr(evals_api, "chat_fn", held)
    return release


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


async def test_a_run_records_progress_and_the_report(client, monkeypatch):
    release = _held(monkeypatch, scripted)  # still running at the second POST
    agent_id = await _agent(client, template_id="cod_confirmation")
    await client.put(f"/api/agents/{agent_id}/evals/suite", json={"yaml": suite_yaml(agent_id)})

    r = await client.post(f"/api/agents/{agent_id}/evals/runs", json={"runs": 1})
    assert r.status_code == 202, r.text
    run = r.json()
    assert run["status"] == "running" and run["progress"]["total"] == 2 and run["agent_version"] == 1
    try:
        again = await client.post(f"/api/agents/{agent_id}/evals/runs", json={})
        assert again.status_code == 409
    finally:
        release.set()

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

    assert (await client.post(path, json={"only": ["polite", "missing"]})).status_code == 422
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


# ── The prompt loop ───────────────────────────────────────────────────────────

RULE = "Never say ठीक है; say जी हाँ."


async def improving(messages, **kwargs) -> llm.ChatResult:
    """Drafts add RULE to the prompt; the agent follows it once it's there."""
    if messages[0]["content"].startswith("You improve the system prompt"):
        current = messages[1]["content"].split("<<<\n", 1)[1].split("\n>>>", 1)[0]
        draft = {"diagnosis": "It says ठीक.", "changes": ["Say जी हाँ"], "system_prompt": f"{current}\n{RULE}"}
        return llm.ChatResult(message={"content": json.dumps(draft, ensure_ascii=False)}, latency_ms=5)
    if "role-playing" not in messages[0]["content"] and RULE in messages[0]["content"]:
        return llm.ChatResult(message={"content": "जी हाँ।"}, latency_ms=50)
    return await scripted(messages, **kwargs)


async def _baseline(client) -> tuple[str, dict]:
    agent_id = await _agent(client, template_id="cod_confirmation")
    await client.put(f"/api/agents/{agent_id}/evals/suite", json={"yaml": suite_yaml(agent_id)})
    run = (await client.post(f"/api/agents/{agent_id}/evals/runs", json={})).json()
    await _finish()
    return agent_id, (await client.get(f"/api/evals/runs/{run['id']}")).json()


async def test_a_draft_that_fixes_failures_can_be_applied(client, monkeypatch):
    monkeypatch.setattr(evals_api, "chat_fn", improving)
    agent_id, base = await _baseline(client)
    assert base["pass_rate"] == 0.5

    release = _held(monkeypatch, improving)  # still drafting when the POST returns
    try:
        r = await client.post(f"/api/evals/runs/{base['id']}/improve")
    finally:
        release.set()
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "candidate" and r.json()["phase"] == "drafting" and r.json()["progress"]["total"] == 2
    await _finish()
    draft = (await client.get(f"/api/evals/runs/{r.json()['id']}")).json()
    assert draft["status"] == "done" and draft["phase"] == "testing" and draft["baseline_run_id"] == base["id"]
    assert draft["candidate"]["system_prompt"].endswith(RULE) and draft["candidate"]["changes"] == ["Say जी हाँ"]
    comparison = draft["comparison"]
    assert comparison["verdict"] == "better" and comparison["pass_rate"] == {"before": 0.5, "after": 1.0}
    assert {"scenario": "strict", "before": 0.0, "after": 1.0} in comparison["scenarios"]

    applied = await client.post(f"/api/evals/runs/{draft['id']}/apply")
    assert applied.status_code == 200 and applied.json()["version"] == 2
    agent = (await client.get(f"/api/agents/{agent_id}")).json()
    assert agent["version"] == 2 and agent["config"]["system_prompt"].endswith(RULE)
    assert (await client.post(f"/api/evals/runs/{draft['id']}/apply")).status_code == 409
    # The baseline is now a version behind: drafting from it again is refused.
    stale = await client.post(f"/api/evals/runs/{base['id']}/improve")
    assert stale.status_code == 409 and "v1 → v2" in stale.json()["detail"]


def slipping(slips: int):
    """`improving`, except the draft's first `slips` calls with the polite
    caller say "paris": a fault that shows up only some of the time."""
    left = slips

    async def chat(messages, **kwargs) -> llm.ChatResult:
        nonlocal left
        system = messages[0]["content"]
        if "role-playing" in system and "politely" in system:
            spoke = any(m["role"] == "assistant" for m in messages)  # one line, so one reply a call
            return llm.ChatResult(message={"content": "[HANGUP]" if spoke else "haan ji, politely"}, latency_ms=1)
        heard = messages[-1]["content"] if messages[-1]["role"] == "user" else ""
        if RULE in system and "politely" in heard and left:
            left -= 1
            return llm.ChatResult(message={"content": "paris, जी हाँ।"}, latency_ms=50)
        return await improving(messages, **kwargs)

    return chat


async def test_a_dip_is_run_again_before_it_sinks_a_draft(client, monkeypatch):
    agent_id = await _agent(client, template_id="cod_confirmation")
    three = suite_yaml(agent_id).replace("You agree.", "You agree politely.", 1) + """  - id: stricter
    caller: You agree.
    expect: {never_says: ['ठीक']}
"""
    await client.put(f"/api/agents/{agent_id}/evals/suite", json={"yaml": three})
    base = (await client.post(f"/api/agents/{agent_id}/evals/runs", json={})).json()
    await _finish()

    async def draft(slips: int) -> dict:
        monkeypatch.setattr(evals_api, "chat_fn", slipping(slips))
        r = await client.post(f"/api/evals/runs/{base['id']}/improve")
        await _finish()
        return (await client.get(f"/api/evals/runs/{r.json()['id']}")).json()

    chance = await draft(1)  # polite slips once, then passes when run again
    assert chance["phase"] == "rechecking" and chance["progress"] == {"done": 5, "passed": 4, "total": 5}
    comparison = chance["comparison"]
    assert comparison["verdict"] == "better" and comparison["rechecked"] == {"polite": {"before": 1.0, "after": 1.0}}
    assert {"scenario": "polite", "before": 1.0, "after": 0.0} in comparison["scenarios"]

    real = await draft(2)  # polite slips again on the second try
    assert real["comparison"]["verdict"] == "worse" and real["comparison"]["worse"] == ["polite"]
    assert real["comparison"]["rechecked"] == {"polite": {"before": 1.0, "after": 0.0}}
    assert (await client.post(f"/api/evals/runs/{real['id']}/apply")).status_code == 409
    assert (await client.post(f"/api/evals/runs/{chance['id']}/apply")).status_code == 200


async def test_drafts_are_gated(client, monkeypatch):
    agent_id, base = await _baseline(client)  # the plain script: drafts change nothing it says

    async def same_prompt(messages, **kwargs):
        if messages[0]["content"].startswith("You improve"):
            return llm.ChatResult(message={"content": '{"diagnosis": "The test is wrong.", "system_prompt": ""}'}, latency_ms=5)
        return await scripted(messages, **kwargs)

    monkeypatch.setattr(evals_api, "chat_fn", same_prompt)
    r = await client.post(f"/api/evals/runs/{base['id']}/improve")
    await _finish()
    failed = (await client.get(f"/api/evals/runs/{r.json()['id']}")).json()
    assert failed["status"] == "failed" and "no prompt" in failed["error"]
    assert (await client.post(f"/api/evals/runs/{failed['id']}/apply")).status_code == 409

    monkeypatch.setattr(evals_api, "chat_fn", improving)
    # Now polite forbids what the draft makes the agent say: it fixes strict but breaks polite.
    await client.put(f"/api/agents/{agent_id}/evals/suite", json={"yaml": suite_yaml(agent_id).replace("paris", "हाँ")})
    r = await client.post(f"/api/evals/runs/{base['id']}/improve")
    await _finish()
    worse = (await client.get(f"/api/evals/runs/{r.json()['id']}")).json()
    assert worse["comparison"]["verdict"] == "worse" and worse["comparison"]["worse"] == ["polite"]
    r = await client.post(f"/api/evals/runs/{worse['id']}/apply")
    assert r.status_code == 409 and "no scenario worse" in r.json()["detail"]

    passing = await client.post(f"/api/agents/{agent_id}/evals/runs", json={"only": ["polite"]})
    await _finish()
    r = await client.post(f"/api/evals/runs/{passing.json()['id']}/improve")
    assert r.status_code == 409 and "nothing to improve" in r.json()["detail"]

    # Deleting the agent takes its suite and runs with it.
    assert (await client.delete(f"/api/agents/{agent_id}")).status_code == 200
    assert (await client.get(f"/api/evals/runs/{base['id']}")).status_code == 404
