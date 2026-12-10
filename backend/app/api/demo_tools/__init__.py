"""
Built-in demo tool endpoints (public): the webhooks the templates and the demo
agent call, so tool calling works in a test call before you have a backend.

Each module is a tiny fake backend with in-memory state (a restart clears it)
in Asia/Kolkata time. Calendars and table bookings are kept per call, so test
calls running side by side don't take each other's slots. Bad input never raises; it returns {"error", "message"}
with a short message the LLM can relay.
"""
from __future__ import annotations

from fastapi import APIRouter

from app.agents.templates import demo_tools as demo_tool_definitions
from app.api.demo_tools import appointments, leads, orders, restaurant

router = APIRouter(prefix="/api/demo-tools", tags=["demo-tools"])


@router.get("")
async def list_demo_tools():
    """The WebhookTool definitions for every demo tool (URLs point at this server)."""
    return {"tools": [t.model_dump(mode="json") for t in demo_tool_definitions()]}


for module in (appointments, restaurant, leads, orders):
    router.include_router(module.router)


def reset_demo_state() -> None:
    for module in (appointments, restaurant, leads, orders):
        module.reset()
