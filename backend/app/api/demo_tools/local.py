"""
Calls to the built-in demo tools, answered in-process.

Agents call their tools by URL, and the demo tools' URLs point at this
server's public address. Going out and back in through that address (an
ngrok tunnel in development) adds latency and fails whenever the tunnel is
down, so requests for /api/demo-tools/ go straight to the router instead.
Every other URL goes to the network as usual.
"""
from __future__ import annotations

from typing import Optional

import httpx
from fastapi import FastAPI

from app.agents.templates import public_api_url


class DemoToolsTransport(httpx.AsyncBaseTransport):
    def __init__(self, *, keep_open: bool = False) -> None:
        from app.api import demo_tools

        app = FastAPI()
        app.include_router(demo_tools.router)
        self._local = httpx.ASGITransport(app=app)
        self._network = httpx.AsyncHTTPTransport()
        self._prefix = f"{public_api_url()}/api/demo-tools/"
        self._keep_open = keep_open

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        transport = self._local if str(request.url).startswith(self._prefix) else self._network
        return await transport.handle_async_request(request)

    async def aclose(self) -> None:
        # Each tool call's client closes its transport on exit; the shared
        # one outlives them.
        if not self._keep_open:
            await self._network.aclose()


_shared: Optional[DemoToolsTransport] = None


def shared_transport() -> DemoToolsTransport:
    """One for the whole process, used by live calls."""
    global _shared
    if _shared is None:
        _shared = DemoToolsTransport(keep_open=True)
    return _shared
