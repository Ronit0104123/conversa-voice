"""
End-to-end smoke test against a RUNNING server (make dev / make backend).

    make smoke                       # http://localhost:7860
    BASE=https://api.example.com make smoke

Checks every HTTP route (happy path + bad input), CORS, and a full WebRTC call
(handshake → greeting → caller turn → agent reply), and prints latency.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import httpx

BASE = os.getenv("BASE", "http://localhost:7860").rstrip("/")


def _admin_token() -> str:
    token = os.getenv("ADMIN_TOKEN", "")
    if not token:  # read from .env without importing the app
        for env in ("../.env", ".env"):
            try:
                for line in open(os.path.join(os.path.dirname(__file__), "..", env)):
                    if line.startswith("ADMIN_TOKEN="):
                        token = line.split("=", 1)[1].strip()
            except OSError:
                pass
    return token


ADMIN = {"Authorization": f"Bearer {_admin_token()}"} if _admin_token() else {}
results: list[tuple[bool, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((ok, name))
    print(f"{'✓' if ok else '✗'} {name}" + (f"  — {detail}" if detail else ""))


def http_checks(c: httpx.Client) -> None:
    r = c.get("/api/health")
    check(r.status_code == 200 and r.json() == {"status": "ok"}, "GET /api/health")

    r = c.get("/api/config")
    cfg = r.json()
    check(r.status_code == 200 and {"stack", "clinic", "features"} <= cfg.keys(), "GET /api/config shape")
    check(not any(s in r.text for s in ("sk-", "gsk_", "API_KEY")), "GET /api/config leaks no secrets")
    stack = cfg["stack"]
    print(f"   stack: STT={stack['stt']['provider']}  LLM={stack['llm']['provider']}:{stack['llm']['model']}  TTS={stack['tts']['provider']}")

    r = c.get("/api/stats")
    check(r.status_code == 200 and "total_calls" in r.json(), "GET /api/stats")

    r = c.get("/api/sessions?limit=5")
    check(r.status_code == 200 and isinstance(r.json()["sessions"], list), "GET /api/sessions")
    r = c.get("/api/sessions?limit=100000")
    check(r.status_code == 200 and len(r.json()["sessions"]) <= 200, "GET /api/sessions caps limit at 200")
    r = c.get("/api/sessions/does-not-exist")
    check(r.status_code == 404, "GET /api/sessions/{bad id} → 404")

    r = c.get("/api/appointments")
    appts = r.json()["appointments"]
    check(r.status_code == 200, "GET /api/appointments")
    check(all(a["patient"].endswith(".") and "dob" not in a for a in appts), "appointments are PHI-minimised")

    r = c.post("/api/leads", json={"name": "Smoke Test", "email": "smoke@example.com", "organization": "QA"})
    check(r.status_code == 201 and r.json().get("ok"), "POST /api/leads valid → 201")
    r = c.post("/api/leads", json={"name": "x", "email": "not-an-email"})
    check(r.status_code == 422, "POST /api/leads bad email → 422")
    r = c.post("/api/leads", json={"name": "", "email": "a@b.co"})
    check(r.status_code == 422, "POST /api/leads empty name → 422")
    r = c.post("/api/leads", json={"name": "x" * 500, "email": "a@b.co"})
    check(r.status_code == 422, "POST /api/leads oversize name → 422")
    r = c.post("/api/leads", content="{not json", headers={"content-type": "application/json"})
    check(r.status_code == 422, "POST /api/leads malformed JSON → 422")

    r = c.options(
        "/start",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    check(r.status_code == 200 and "access-control-allow-origin" in r.headers, "CORS preflight /start")

    r = c.post("/start", json={"transport": "webrtc"})
    check(r.status_code == 200 and "sessionId" in r.json(), "POST /start (webrtc)")
    r = c.post("/start", json={"transport": "carrier-pigeon"})
    check(r.status_code == 400, "POST /start unknown transport → 400")
    r = c.post("/sessions/not-a-session/api/offer", json={"sdp": "x", "type": "offer"})
    check(r.status_code == 404, "POST offer for unknown session → 404")


async def call_check() -> None:
    """Full WebRTC call: greeting, one typed caller turn, agent reply."""
    try:
        from aiortc import RTCPeerConnection, RTCSessionDescription
        from aiortc.mediastreams import AudioStreamTrack
    except ImportError:
        check(False, "WebRTC call", "aiortc not installed")
        return

    async with httpx.AsyncClient(base_url=BASE, timeout=30, headers=ADMIN) as c:
        sid = (await c.post("/start", json={"transport": "webrtc"})).json()["sessionId"]
        pc = RTCPeerConnection()
        pc.addTrack(AudioStreamTrack())  # silence
        dc = pc.createDataChannel("rtvi")
        events: dict[str, float] = {}
        t0 = time.monotonic()
        spoke = asyncio.Event()
        quiet = asyncio.Event()

        @dc.on("open")
        def _open():
            dc.send(json.dumps({"label": "rtvi-ai", "type": "client-ready", "id": "1", "data": {"version": "2.1.0"}}))

        @dc.on("message")
        def _msg(raw):
            m = json.loads(raw)
            if m.get("type") == "bot-started-speaking":
                events.setdefault("first_audio" if "first_audio" not in events else "reply_audio", time.monotonic() - t0)
                spoke.set()
            if m.get("type") == "bot-stopped-speaking":
                quiet.set()
            if m.get("type") == "bot-started-speaking":
                quiet.clear()
            if m.get("type") == "bot-ready":
                events.setdefault("ready", time.monotonic() - t0)

        await pc.setLocalDescription(await pc.createOffer())
        ans = (await c.post(f"/sessions/{sid}/api/offer", json={"sdp": pc.localDescription.sdp, "type": "offer"})).json()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))
        try:
            await asyncio.wait_for(spoke.wait(), 15)
            check(True, "WebRTC call: agent greets", f"first audio {events['first_audio']:.2f}s after offer")
        except asyncio.TimeoutError:
            check(False, "WebRTC call: agent greets", "no audio within 15s")
            await pc.close()
            return
        await asyncio.wait_for(quiet.wait(), 20)  # let the greeting finish, like a caller would
        await asyncio.sleep(0.5)
        sent = time.monotonic() - t0
        dc.send(json.dumps({"label": "rtvi-ai", "type": "send-text", "id": "2",
                            "data": {"content": "What are your hours on Saturday?", "options": {"run_immediately": True}}}))
        for _ in range(60):
            if "reply_audio" in events:
                break
            await asyncio.sleep(0.25)
        ok = "reply_audio" in events
        check(ok, "WebRTC call: agent answers a question",
              f"reply audio {(events['reply_audio'] - sent) * 1000:.0f} ms after caller" if ok else "no reply")
        await asyncio.sleep(8)  # let the reply finish so it is saved
        await pc.close()
        d = {}
        for _ in range(30):  # the call summary is saved after hang-up
            await asyncio.sleep(0.5)
            d = (await c.get(f"/api/sessions/{sid}")).json()
            if d.get("session", {}).get("ended_at"):
                break
        check(len(d.get("transcript", [])) >= 2, "call transcript persisted", f"{len(d.get('transcript', []))} lines")
        check(bool(d["session"].get("ended_at")), "session closed with duration", f"{d['session'].get('duration_secs')}s")


def main() -> int:
    print(f"Smoke testing {BASE}\n")
    try:
        with httpx.Client(base_url=BASE, timeout=15, headers=ADMIN) as c:
            http_checks(c)
        if ADMIN:
            with httpx.Client(base_url=BASE, timeout=15) as anon:
                r = anon.get("/api/sessions")
                check(r.status_code == 401, "private data needs the admin token", f"anonymous → {r.status_code}")
    except httpx.ConnectError:
        print(f"✗ Server not reachable at {BASE}. Start it with `make dev`.")
        return 1
    asyncio.run(call_check())
    failed = [n for ok, n in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
