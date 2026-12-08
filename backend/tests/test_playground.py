"""Public playground + read-only Studio: limits, validation, no secrets."""
import pytest
from httpx import ASGITransport, AsyncClient

from app.api import playground
from app.api.main import app
from app.core.store import CallRepo, init_db

pytestmark = pytest.mark.db


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    playground._hits.clear()
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def test_public_reference_data(client):
    catalog = (await client.get("/api/public/catalog")).json()
    assert {"stt", "llm", "tts"} <= set(catalog)
    assert "api_key" not in str(catalog).lower()
    templates = (await client.get("/api/public/templates")).json()["templates"]
    assert {t["id"] for t in templates} >= {"blank", "customer_support"}


async def test_latency_aggregates_skip_skipped_stages(client):
    await CallRepo.create("lat-1", metrics={"p50_ms": 900.0, "stages": {"llm_ttfb": 400.0, "stt_ttfb": 0.0}})
    body = (await client.get("/api/public/latency")).json()
    assert body["calls"] >= 1
    assert body["median_ms"]["llm_ttfb"] > 0
    assert body["median_ms"].get("stt_ttfb", 1) > 0  # zero (skipped) samples are ignored


async def test_tts_validation_and_missing_key(client):
    assert (await client.post("/api/playground/tts", json={"text": ""})).status_code == 422
    assert (await client.post("/api/playground/tts", json={"text": "x" * 281})).status_code == 422
    # Tests run without provider keys → a clear 503, never a crash.
    assert (await client.post("/api/playground/tts", json={"text": "hi"})).status_code == 503


async def test_stt_rejects_empty_audio(client):
    r = await client.post("/api/playground/stt", files={"audio": ("a.wav", b"", "audio/wav")}, data={"provider": "sarvam"})
    assert r.status_code == 413


async def test_rate_limit(client, monkeypatch):
    monkeypatch.setitem(playground._LIMITS, "tts", 2)
    codes = [(await client.post("/api/playground/tts", json={"text": "hi"})).status_code for _ in range(3)]
    assert codes == [503, 503, 429]


async def test_chat_validation(client):
    assert (await client.post("/api/playground/chat", json={"messages": []})).status_code == 422
    too_long = {"messages": [{"role": "user", "content": "x" * 601}]}
    assert (await client.post("/api/playground/chat", json=too_long)).status_code == 422


async def test_public_read_only_studio(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    await init_db()
    await CallRepo.create(
        "masked-1",
        agent_id="demo",
        caller_number="+919876543210",
        transcript=[{"role": "tool", "text": "update_order", "data": {"ok": True, "arguments": {"address": "Flat 12"}}}],
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        monkeypatch.delenv("PUBLIC_STUDIO", raising=False)
        assert (await anon.get("/api/agents")).status_code == 401
        assert (await anon.get("/api/public/studio")).json() == {"public_read_only": False, "admin": False}

        monkeypatch.setenv("PUBLIC_STUDIO", "1")
        assert (await anon.get("/api/public/studio")).json() == {"public_read_only": True, "admin": False}
        for path in ("/api/agents", "/api/agents/demo", "/api/agents/demo/prompt", "/api/calls", "/api/stats", "/api/catalog"):
            assert (await anon.get(path)).status_code == 200, path
        # Writes still need the token.
        assert (await anon.put("/api/agents/demo", json={"name": "x"})).status_code == 401
        assert (await anon.post("/api/agents", json={"name": "x"})).status_code == 401
        assert (await anon.delete("/api/agents/demo")).status_code == 401
        # Caller numbers are masked for anonymous viewers, shown to the admin.
        call = (await anon.get("/api/calls/masked-1")).json()["call"]
        assert call["caller_number"] == "•••10"
        admin = {"Authorization": "Bearer s3cret"}
        assert (await anon.get("/api/calls/masked-1", headers=admin)).json()["call"]["caller_number"] == "+919876543210"
        # So are tool arguments, which can hold an address.
        assert (await anon.get("/api/calls/masked-1")).json()["transcript"][0]["data"] == {"ok": True}
        full = (await anon.get("/api/calls/masked-1", headers=admin)).json()["transcript"][0]["data"]
        assert full["arguments"] == {"address": "Flat 12"}
