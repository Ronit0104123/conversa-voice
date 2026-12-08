"""
End-to-end smoke test against a RUNNING server (make dev / make backend).

    make smoke                       # http://localhost:7860
    BASE=https://api.example.com make smoke

Checks every HTTP route (happy path + bad input): agents CRUD and versioning,
catalog, templates, calls, demo tools, campaigns, CORS; then a full WebRTC call with the
demo agent (handshake → greeting → caller turn → agent reply), and prints latency.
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
    check(r.status_code == 200 and {"stack", "features"} <= cfg.keys(), "GET /api/config shape")
    check(not any(s in r.text for s in ("sk-", "gsk_", "API_KEY")), "GET /api/config leaks no secrets")

    r = c.get("/api/public/demo")
    demo = r.json() if r.status_code == 200 else {}
    check(r.status_code == 200 and demo.get("agent_id") == "demo", "GET /api/public/demo")
    check("system_prompt" not in r.text, "public demo exposes no prompt")
    if demo:
        s = demo["stack"]
        print(f"   demo stack: STT={s['stt']['provider']}  LLM={s['llm']['provider']}:{s['llm']['model']}  TTS={s['tts']['provider']}:{s['tts']['voice']}")

    r = c.get("/api/catalog")
    cat = r.json() if r.status_code == 200 else {}
    check(r.status_code == 200 and {"stt", "llm", "tts"} <= cat.keys(), "GET /api/catalog")
    if cat:
        missing = [f"{svc}:{p['id']}" for svc in ("stt", "llm", "tts") for p in cat[svc] if not p["key_present"]]
        print(f"   providers without a key (would use mock): {', '.join(missing) or 'none'}")
    r = c.get("/api/templates")
    check(r.status_code == 200 and len(r.json()["templates"]) >= 5, "GET /api/templates")

    r = c.get("/api/stats")
    check(r.status_code == 200 and "total_calls" in r.json(), "GET /api/stats")

    # Agent lifecycle on a throwaway agent.
    r = c.post("/api/agents", json={"name": "Smoke test agent", "template_id": "appointment_booking"})
    check(r.status_code == 201 and r.json().get("version") == 1, "POST /api/agents (from template) → 201")
    if r.status_code == 201:
        agent = r.json()
        aid, config = agent["id"], agent["config"]
        config["turn_taking"]["interruption_min_words"] = 2
        r = c.put(f"/api/agents/{aid}", json={"config": config})
        check(r.status_code == 200 and r.json()["version"] == 2, "PUT /api/agents/{id} config → version 2")
        r = c.put(f"/api/agents/{aid}", json={"config": {"turn_taking": {"interruption_min_words": 99}}})
        check(r.status_code == 422, "PUT /api/agents/{id} invalid config → 422")
        r = c.get(f"/api/agents/{aid}/versions")
        check(r.status_code == 200 and [v["version"] for v in r.json()["versions"]] == [2, 1], "GET versions")
        r = c.get(f"/api/agents/{aid}/prompt")
        check(r.status_code == 200 and "Studio Lumen" in r.json()["system_prompt"], "GET rendered prompt")
        r = c.post(f"/api/agents/{aid}/duplicate")
        check(r.status_code == 201 and r.json()["name"].endswith("(copy)"), "POST duplicate → 201")
        if r.status_code == 201:
            c.delete(f"/api/agents/{r.json()['id']}")
        r = c.delete(f"/api/agents/{aid}")
        check(r.status_code == 200 and r.json() == {"ok": True}, "DELETE /api/agents/{id}")
        check(c.get(f"/api/agents/{aid}").status_code == 404, "deleted agent → 404")
    r = c.delete("/api/agents/demo")
    check(r.status_code == 409, "DELETE demo agent → 409")

    r = c.get("/api/calls?limit=5")
    check(r.status_code == 200 and isinstance(r.json()["calls"], list), "GET /api/calls")
    r = c.get("/api/calls?limit=100000")
    check(r.status_code == 200 and len(r.json()["calls"]) <= 200, "GET /api/calls caps limit at 200")
    r = c.get("/api/calls?agent_id=demo&limit=5")
    check(r.status_code == 200 and all(x["agent_id"] == "demo" for x in r.json()["calls"]), "GET /api/calls?agent_id filters")
    r = c.get("/api/calls/does-not-exist")
    check(r.status_code == 404, "GET /api/calls/{bad id} → 404")

    # Built-in demo tools (public; what the demo agent calls mid-conversation).
    r = c.post("/api/demo-tools/check_availability", json={"arguments": {"time_of_day": "afternoon"}})
    slots = r.json().get("slots", []) if r.status_code == 200 else []
    check(bool(slots), "POST /api/demo-tools/check_availability", slots[0]["spoken"] if slots else r.text[:80])
    r = c.post("/api/demo-tools/check_availability", content="{not json", headers={"content-type": "application/json"})
    check(r.status_code == 200, "demo tool with malformed JSON → 200, no crash")
    r = c.post("/api/demo-tools/book_appointment", json={"arguments": {"slot_id": "nope", "name": "Smoke"}})
    check(r.status_code == 200 and r.json().get("error") == "invalid_slot", "demo book_appointment bad slot → error")
    r = c.post("/api/demo-tools/update_order", json={"arguments": {"order_id": "ZV1001", "action": "confirm"}})
    check(r.status_code == 200 and r.json().get("status") == "confirmed", "POST /api/demo-tools/update_order")

    campaign_checks(c)


    r = c.options(
        "/start",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    check(r.status_code == 200 and "access-control-allow-origin" in r.headers, "CORS preflight /start")

    r = c.post("/start", json={"transport": "webrtc", "body": {"agent_id": "demo"}})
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
        start = {"transport": "webrtc", "body": {"agent_id": "demo"}}
        sid = (await c.post("/start", json=start)).json()["sessionId"]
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
                            "data": {"content": "What can I build with Conversa?", "options": {"run_immediately": True}}}))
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
            r = await c.get(f"/api/calls/{sid}")
            d = r.json() if r.status_code == 200 else {}
            if d.get("call", {}).get("ended_at"):
                break
        call = d.get("call", {})
        check(len(d.get("transcript", [])) >= 2, "call transcript persisted", f"{len(d.get('transcript', []))} lines")
        check(bool(call.get("ended_at")), "call closed with duration", f"{call.get('duration_secs')}s")
        check(call.get("agent_id") == "demo", "call recorded against the demo agent", f"agent_id={call.get('agent_id')}")


def campaign_checks(c: httpx.Client) -> None:
    r = c.get("/api/campaigns/telephony")
    check(r.status_code == 200 and "configured" in r.json(), "GET /api/campaigns/telephony")
    r = c.post("/api/campaigns", json={"name": "Smoke campaign", "agent_id": "demo"})
    check(r.status_code == 201 and r.json().get("status") == "draft", "POST /api/campaigns → draft")
    if r.status_code != 201:
        return
    cid = r.json()["id"]
    try:
        csv = "phone,customer_name\n98765 43210,Asha\n12345,Bad\n+91 98765 43210,Dupe\n"
        r = c.post(f"/api/campaigns/{cid}/contacts", files={"file": ("list.csv", csv, "text/csv")})
        body = r.json() if r.status_code == 200 else {}
        check(body.get("added") == 1 and body.get("rejected") == 2, "upload contacts CSV", f"{body.get('added')} added")
        r = c.get(f"/api/campaigns/{cid}/contacts")
        check(r.status_code == 200 and r.json()["contacts"][0]["phone"] == "+919876543210", "GET contacts (normalised E.164)")
        r = c.put(f"/api/campaigns/{cid}", json={"settings": {"window": {"start": "19:00", "end": "10:00"}}})
        check(r.status_code == 422, "invalid call window → 422")
        r = c.get(f"/api/campaigns/{cid}/export")
        check(r.status_code == 200 and r.text.startswith("row,phone"), "GET export CSV")
        r = c.post(f"/api/campaigns/{cid}/pause")
        check(r.status_code == 409, "pausing a draft → 409")
    finally:
        r = c.delete(f"/api/campaigns/{cid}")
        check(r.status_code == 200, "DELETE /api/campaigns/{id}")


def main() -> int:
    print(f"Smoke testing {BASE}\n")
    try:
        with httpx.Client(base_url=BASE, timeout=15, headers=ADMIN) as c:
            http_checks(c)
        if ADMIN:
            with httpx.Client(base_url=BASE, timeout=15) as anon:
                public = anon.get("/api/public/studio").json().get("public_read_only")
                r = anon.get("/api/calls")
                if public:
                    check(r.status_code == 200, "public read-only Studio: anonymous can read", f"→ {r.status_code}")
                else:
                    check(r.status_code == 401, "private data needs the admin token", f"anonymous → {r.status_code}")
                w = anon.put("/api/agents/demo", json={"name": "x"})
                check(w.status_code == 401, "writes always need the admin token", f"anonymous PUT → {w.status_code}")
                cp = anon.post("/api/copilot", json={"messages": [{"role": "user", "content": "hi"}]})
                check(cp.status_code == 401, "Copilot needs the admin token", f"anonymous → {cp.status_code}")
    except httpx.ConnectError:
        print(f"✗ Server not reachable at {BASE}. Start it with `make dev`.")
        return 1
    asyncio.run(call_check())
    failed = [n for ok, n in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
