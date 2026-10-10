import pytest
from httpx import ASGITransport, AsyncClient

from app.api.main import app
from app.core.store import init_db


@pytest.fixture
async def client():
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_config_never_leaks_keys(client):
    r = await client.get("/api/config")
    body = r.json()
    assert body["clinic"]["name"]
    assert body["stack"]["llm"]["configured_provider"] == "ollama"
    assert "sk-" not in r.text


async def test_appointments_are_phi_minimised(client):
    r = await client.get("/api/appointments")
    appts = r.json()["appointments"]
    assert appts, "seed data should include upcoming appointments"
    for a in appts:
        assert a["patient"].endswith("."), "only first name + last initial"
        assert "dob" not in a


async def test_stats_and_leads(client):
    r = await client.post("/api/leads", json={"name": "Dana", "email": "dana@example.com", "organization": "Clinic"})
    assert r.status_code == 201
    bad = await client.post("/api/leads", json={"name": "x", "email": "not-an-email"})
    assert bad.status_code == 422
    stats = (await client.get("/api/stats")).json()
    assert stats["leads"] >= 1


async def test_unknown_session_404(client):
    r = await client.get("/api/sessions/nope")
    assert r.status_code == 404


async def test_private_data_requires_admin_token(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    for path in ("/api/sessions", "/api/appointments", "/api/stats"):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers={"Authorization": "Bearer wrong"})).status_code == 401
        assert (await client.get(path, headers={"Authorization": "Bearer s3cret"})).status_code == 200
    # Public endpoints stay public.
    assert (await client.get("/api/config")).status_code == 200
