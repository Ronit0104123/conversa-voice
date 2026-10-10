import uuid
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.main import app
from app.core.store import CallRepo, init_db

HEALTHCARE_WORDS = ("patient", "clinic", "medical", "doctor", "hipaa", "prescription", "insurance")


@pytest.fixture
async def client(monkeypatch):
    # No ADMIN_TOKEN: admin routes are open to localhost (the ASGI test client).
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def _create(client, **body) -> dict:
    body.setdefault("name", f"Agent {uuid.uuid4().hex[:6]}")
    r = await client.post("/api/agents", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ── public ────────────────────────────────────────────────────────────────────

async def test_health(client):
    assert (await client.get("/api/health")).json() == {"status": "ok"}


async def test_config_is_generic_and_never_leaks_keys(client):
    r = await client.get("/api/config")
    body = r.json()
    assert set(body) == {"stack", "features"}
    assert {"stt", "llm", "tts"} <= body["stack"].keys()
    assert "sk-" not in r.text and "API_KEY" not in r.text


async def test_public_demo_agent(client):
    r = await client.get("/api/public/demo")
    assert r.status_code == 200
    body = r.json()
    assert body["agent_id"] == "demo"
    assert body["agent_name"] == "Ava"
    assert body["stack"]["stt"]["provider"] == "deepgram_flux"
    assert body["stack"]["llm"] == {"provider": "ollama", "model": "gpt-oss:120b-cloud"}
    assert body["stack"]["tts"]["voice"] == "priya"
    assert "system_prompt" not in r.text and "config" not in body


async def test_leads(client):
    r = await client.post("/api/leads", json={"name": "Dana", "email": "dana@example.com", "organization": "Acme"})
    assert r.status_code == 201
    assert (await client.post("/api/leads", json={"name": "x", "email": "not-an-email"})).status_code == 422
    assert (await client.get("/api/stats")).json()["leads"] >= 1


async def test_retired_endpoints_are_gone(client):
    for path in ("/api/sessions", "/api/appointments"):
        assert (await client.get(path)).status_code == 404


# ── catalog & templates ───────────────────────────────────────────────────────

async def test_catalog_shape(client):
    cat = (await client.get("/api/catalog")).json()
    ids = {s: [p["id"] for p in cat[s]] for s in ("stt", "llm", "tts")}
    assert ids["stt"] == ["deepgram_flux", "deepgram", "sarvam"]
    assert set(ids["llm"]) == {"ollama", "groq", "anthropic", "openai", "google"}
    assert set(ids["tts"]) == {"sarvam", "deepgram_flux", "deepgram", "cartesia", "elevenlabs", "inworld"}

    flux = cat["stt"][0]
    assert flux["owns_turn_detection"] is True and flux["default_model"] == "flux-general-en"
    assert flux["key_present"] is False  # tests run without provider keys
    assert all(p["owns_turn_detection"] is False for p in cat["stt"][1:])

    sarvam = next(p for p in cat["tts"] if p["id"] == "sarvam")
    assert sarvam["default_voice"] == "priya"
    assert {"aditya", "priya", "sophia"} <= {v["id"] for v in sarvam["voices"]}
    for entry in (*cat["stt"], *cat["llm"], *cat["tts"]):
        assert {"label", "key_present", "free_tier", "latency", "notes", "models", "languages", "default_model"} <= entry.keys()
    assert all("voices" in p and "default_voice" in p for p in cat["tts"])


async def test_templates_are_general_purpose(client):
    r = await client.get("/api/templates")
    templates = r.json()["templates"]
    assert [t["id"] for t in templates] == [
        "blank", "customer_support", "appointment_booking", "lead_qualification", "restaurant_reservations",
    ]
    lowered = r.text.lower()
    assert not [w for w in HEALTHCARE_WORDS if w in lowered]
    booking = next(t for t in templates if t["id"] == "appointment_booking")
    assert [t["name"] for t in booking["config"]["tools"]] == ["check_availability", "book_appointment"]
    assert booking["config"]["tools"][0]["url"].endswith("/api/demo-tools/check_availability")


async def test_demo_agent_has_no_healthcare_copy(client):
    config = (await client.get("/api/agents/demo")).json()["config"]
    text = (config["system_prompt"] + config["knowledge"] + config["first_message"]).lower()
    assert not [w for w in HEALTHCARE_WORDS if w in text]
    assert {t["name"] for t in config["tools"]} == {"check_availability", "book_appointment"}


# ── agents ────────────────────────────────────────────────────────────────────

async def test_agent_crud_and_versioning(client):
    agent = await _create(client, name="Salon", template_id="appointment_booking", description="Books cuts")
    assert agent["version"] == 1 and agent["is_public"] is False and agent["calls"] == 0
    assert agent["stack"] == {"stt": "deepgram_flux", "llm": "ollama:gpt-oss:120b-cloud", "tts": "sarvam:priya"}
    agent_id = agent["id"]

    listed = (await client.get("/api/agents")).json()["agents"]
    assert any(a["id"] == agent_id and "config" not in a for a in listed)

    config = agent["config"]
    config["turn_taking"]["interruption_min_words"] = 3
    r = await client.put(f"/api/agents/{agent_id}", json={"config": config, "name": "Salon desk"})
    assert r.status_code == 200
    assert r.json()["version"] == 2 and r.json()["name"] == "Salon desk"
    assert r.json()["config"]["turn_taking"]["interruption_min_words"] == 3

    # Saving the same config again doesn't create a new version.
    r = await client.put(f"/api/agents/{agent_id}", json={"config": config, "description": "New"})
    assert r.json()["version"] == 2 and r.json()["description"] == "New"

    versions = (await client.get(f"/api/agents/{agent_id}/versions")).json()["versions"]
    assert [v["version"] for v in versions] == [2, 1]
    v1 = (await client.get(f"/api/agents/{agent_id}/versions/1")).json()
    assert v1["version"] == 1 and v1["config"]["turn_taking"]["interruption_min_words"] == 0
    assert (await client.get(f"/api/agents/{agent_id}/versions/9")).status_code == 404

    assert (await client.delete(f"/api/agents/{agent_id}")).json() == {"ok": True}
    assert (await client.get(f"/api/agents/{agent_id}")).status_code == 404
    assert (await client.delete(f"/api/agents/{agent_id}")).status_code == 404


async def test_create_defaults_to_blank_and_config_wins(client):
    blank = await _create(client)
    assert blank["config"]["tools"] == [] and blank["config"]["stt"]["provider"] == "deepgram_flux"
    custom = await _create(client, template_id="customer_support", config={"agent_name": "Zed"})
    assert custom["config"]["agent_name"] == "Zed" and custom["config"]["knowledge"] == ""
    r = await client.post("/api/agents", json={"name": "x", "template_id": "nope"})
    assert r.status_code == 422


async def test_invalid_config_is_422_with_details(client):
    agent = await _create(client)
    bad = {"config": {"turn_taking": {"interruption_min_words": 99}}}
    r = await client.put(f"/api/agents/{agent['id']}", json=bad)
    assert r.status_code == 422
    assert any("interruption_min_words" in e["loc"] for e in r.json()["detail"])

    tool = {"name": "1bad name", "url": "http://x"}
    r = await client.put(f"/api/agents/{agent['id']}", json={"config": {"tools": [tool]}})
    assert r.status_code == 422
    assert (await client.post("/api/agents", json={"name": ""})).status_code == 422
    # Nothing was saved.
    assert (await client.get(f"/api/agents/{agent['id']}")).json()["version"] == 1


async def test_duplicate(client):
    source = await _create(client, name="Support", template_id="customer_support")
    await client.put(f"/api/agents/{source['id']}", json={"phone_numbers": ["+1 415 555 0100"], "is_public": True})
    r = await client.post(f"/api/agents/{source['id']}/duplicate")
    assert r.status_code == 201
    copy = r.json()
    assert copy["name"] == "Support (copy)" and copy["id"] != source["id"]
    assert copy["is_public"] is False and copy["phone_numbers"] == [] and copy["version"] == 1
    assert copy["config"] == source["config"]
    assert (await client.post("/api/agents/missing/duplicate")).status_code == 404


async def test_demo_agent_cannot_be_deleted_but_can_be_edited(client):
    assert (await client.delete("/api/agents/demo")).status_code == 409
    before = (await client.get("/api/agents/demo")).json()
    r = await client.put("/api/agents/demo", json={"description": "Edited"})
    assert r.status_code == 200 and r.json()["description"] == "Edited"
    await client.put("/api/agents/demo", json={"description": before["description"]})


async def test_phone_numbers_validated_and_unique(client):
    a = await _create(client)
    b = await _create(client)
    number = f"+91 98{uuid.uuid4().int % 10**8:08d}"
    r = await client.put(f"/api/agents/{a['id']}", json={"phone_numbers": [number, number, " "]})
    assert r.status_code == 200 and r.json()["phone_numbers"] == [number]
    # Same last 10 digits in a different format → taken.
    r = await client.put(f"/api/agents/{b['id']}", json={"phone_numbers": ["0" + number[4:]]})
    assert r.status_code == 409
    assert (await client.put(f"/api/agents/{b['id']}", json={"phone_numbers": ["call me"]})).status_code == 422
    # Re-saving its own number is fine.
    assert (await client.put(f"/api/agents/{a['id']}", json={"phone_numbers": [number]})).status_code == 200


async def test_rendered_prompt(client):
    agent = await _create(client, template_id="appointment_booking")
    body = (await client.get(f"/api/agents/{agent['id']}/prompt")).json()
    assert "Studio Lumen" in body["system_prompt"] and "{{business}}" not in body["system_prompt"]
    assert "check_availability" in body["system_prompt"]
    assert body["first_message"].startswith("Hi, thanks for calling Studio Lumen, this is Ava")
    assert body["variables"] == ["agent_name", "business"]
    assert (await client.get("/api/agents/missing/prompt")).status_code == 404


# ── calls & stats ─────────────────────────────────────────────────────────────

async def test_calls_filtering_detail_and_stats(client):
    agent = await _create(client, name="Caller")
    other = await _create(client, name="Other")
    ids = [uuid.uuid4().hex for _ in range(3)]
    for i, call_id in enumerate(ids):
        await CallRepo.create(
            call_id,
            agent_id=agent["id"] if i < 2 else other["id"],
            agent_version=1,
            started_at=datetime.now(timezone.utc),
            ended_at=datetime.now(timezone.utc),
            duration_secs=30.0 + i,
            outcome="tool_used" if i == 0 else "completed",
            stages=[{"code": "connected", "at": "t"}, {"code": "ended", "at": "t"}],
            transcript=[{"role": "assistant", "text": "Hi", "at": "t"}, {"role": "user", "text": "Hello", "at": "t", "interrupted": True}],
            turn_count=1,
            metrics={"p50_ms": 800.0 + i, "p95_ms": 900.0, "user_to_bot_ms": [800.0], "stages": {"llm_ttfb": 400.0}},
            usage={"cost_usd": 0.01},
            stack={"llm": "ollama"},
        )
    # Retired fields are ignored rather than crashing the save.
    await CallRepo.save(ids[0], patient_id="legacy", turn_count=2)

    calls = (await client.get(f"/api/calls?agent_id={agent['id']}")).json()["calls"]
    assert {c["id"] for c in calls} == set(ids[:2])
    assert all(c["agent_name"] == "Caller" and c["agent_version"] == 1 for c in calls)
    assert calls[0]["stages"] == ["connected", "ended"]
    assert len((await client.get("/api/calls?limit=1")).json()["calls"]) == 1
    assert (await client.get(f"/api/agents/{agent['id']}")).json()["calls"] == 2

    detail = (await client.get(f"/api/calls/{ids[0]}")).json()
    assert detail["call"]["turn_count"] == 2 and detail["call"]["outcome"] == "tool_used"
    assert detail["transcript"][1] == {
        "id": 1, "role": "user", "text": "Hello", "data": None, "interrupted": True, "created_at": "t",
    }
    assert detail["latency"] == {"user_to_bot": 800.0, "llm_ttfb": 400.0}
    assert detail["turn_latencies_ms"] == [800.0]
    assert (await client.get("/api/calls/nope")).status_code == 404

    stats = (await client.get(f"/api/stats?agent_id={agent['id']}")).json()
    assert stats["total_calls"] == 2 and stats["calls_today"] == 2
    assert stats["outcomes"] == {"tool_used": 1, "completed": 1}
    assert stats["median_latency_ms"] == 800.5 and stats["avg_duration_secs"] == 30.5
    assert stats["total_cost_usd"] == 0.02
    assert stats["agents"] >= 3 and stats["leads"] >= 0


# ── auth ──────────────────────────────────────────────────────────────────────

async def test_private_routes_require_admin_token(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    private = (
        ("GET", "/api/agents"), ("POST", "/api/agents"), ("GET", "/api/agents/demo"), ("PUT", "/api/agents/demo"),
        ("DELETE", "/api/agents/demo"), ("POST", "/api/agents/demo/duplicate"), ("GET", "/api/agents/demo/versions"),
        ("GET", "/api/agents/demo/versions/1"), ("GET", "/api/agents/demo/prompt"), ("GET", "/api/calls"),
        ("GET", "/api/calls/x"), ("GET", "/api/stats"), ("GET", "/api/catalog"), ("GET", "/api/templates"),
    )
    for method, path in private:
        assert (await client.request(method, path)).status_code == 401, path
        bad = {"Authorization": "Bearer wrong"}
        assert (await client.request(method, path, headers=bad)).status_code == 401, path
    ok = {"Authorization": "Bearer s3cret"}
    for path in ("/api/agents", "/api/agents/demo", "/api/calls", "/api/stats", "/api/templates"):
        assert (await client.get(path, headers=ok)).status_code == 200, path
    # Public endpoints stay public.
    for path in ("/api/health", "/api/config", "/api/public/demo", "/api/demo-tools"):
        assert (await client.get(path)).status_code == 200, path
    r = await client.post("/api/demo-tools/check_availability", json={"arguments": {}})
    assert r.status_code == 200


async def test_remote_requests_need_token_even_without_one_configured(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    await init_db()
    transport = ASGITransport(app=app, client=("203.0.113.9", 4000))
    async with AsyncClient(transport=transport, base_url="http://test") as remote:
        assert (await remote.get("/api/agents")).status_code == 401
        assert (await remote.get("/api/public/demo")).status_code == 200
