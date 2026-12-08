"""WebhookTool definitions for the built-in demo endpoints (app/api/demo_tools).

Templates attach these so a new agent can book, reserve, save leads and
update orders in a test call; pointing the URL at your own API is all it
takes to go live.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import app.config  # noqa: F401  (loads .env so PUBLIC_API_URL is set)
from app.agents.schema import WebhookTool


def public_api_url() -> str:
    """Base URL the runtime uses to reach this API."""
    return (os.getenv("PUBLIC_API_URL") or "http://localhost:7860").rstrip("/")


def demo_tool_url(name: str) -> str:
    return f"{public_api_url()}/api/demo-tools/{name}"


def _params(properties: Dict[str, Dict[str, Any]], required: List[str]) -> Dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}


def check_availability_tool(description: Optional[str] = None) -> WebhookTool:
    return WebhookTool(
        name="check_availability",
        description=description
        or "Find open appointment slots. Returns up to two slots, each with a slot_id and how to say it.",
        parameters=_params(
            {
                "date": {"type": "string", "description": "Preferred day as YYYY-MM-DD. Omit for the next open day."},
                "time_of_day": {
                    "type": "string",
                    "enum": ["morning", "afternoon", "evening", "any"],
                    "description": "Preferred part of the day.",
                },
            },
            [],
        ),
        url=demo_tool_url("check_availability"),
    )


def book_appointment_tool(description: Optional[str] = None) -> WebhookTool:
    return WebhookTool(
        name="book_appointment",
        description=description
        or "Book a slot returned by check_availability, after the caller has picked it and given their name.",
        parameters=_params(
            {
                "slot_id": {"type": "string", "description": "slot_id from check_availability."},
                "name": {"type": "string", "description": "The caller's full name."},
                "phone": {"type": "string", "description": "Callback number, if the caller gave one."},
                "purpose": {"type": "string", "description": "Short reason for the appointment."},
            },
            ["slot_id", "name"],
        ),
        url=demo_tool_url("book_appointment"),
    )


def save_lead_tool() -> WebhookTool:
    return WebhookTool(
        name="save_lead",
        description="Save the lead to the CRM at the end of the conversation, with everything you learned.",
        parameters=_params(
            {
                "name": {"type": "string", "description": "Contact's full name."},
                "company": {"type": "string", "description": "Company or organization."},
                "need": {"type": "string", "description": "What they want to solve, in a sentence."},
                "budget": {"type": "string", "description": "Budget range, as they said it."},
                "timeline": {"type": "string", "description": "When they want to start."},
                "decision_maker": {"type": "string", "description": "Who signs off, e.g. 'self' or 'their CTO'."},
                "interest": {"type": "string", "enum": ["hot", "warm", "cold"], "description": "How keen they sounded."},
                "next_step": {
                    "type": "string",
                    "enum": ["meeting_booked", "send_info", "callback", "not_interested"],
                    "description": "What was agreed.",
                },
                "email": {"type": "string", "description": "Email address, if given."},
                "phone": {"type": "string", "description": "Phone number, if given."},
            },
            ["name"],
        ),
        url=demo_tool_url("save_lead"),
    )


def reserve_table_tool() -> WebhookTool:
    return WebhookTool(
        name="reserve_table",
        description="Reserve a table once you have the date, time, party size and a name.",
        parameters=_params(
            {
                "date": {"type": "string", "description": "Day as YYYY-MM-DD."},
                "time": {"type": "string", "description": "Time as HH:MM, 24-hour."},
                "party_size": {"type": "integer", "description": "Number of guests."},
                "name": {"type": "string", "description": "Name for the reservation."},
            },
            ["date", "time", "party_size", "name"],
        ),
        url=demo_tool_url("reserve_table"),
    )


def update_order_tool() -> WebhookTool:
    return WebhookTool(
        name="update_order",
        description=(
            "Record the customer's decision on their cash-on-delivery order. Only call it after you have read "
            "the order out and the customer has answered; saying who they are is not a decision. Call it again "
            "only if they change their mind."
        ),
        parameters=_params(
            {
                "order_id": {"type": "string", "description": "The order id from the call details."},
                "action": {
                    "type": "string",
                    "enum": ["confirm", "cancel", "reschedule", "update_address"],
                    "description": "What the customer wants.",
                },
                "reason": {"type": "string", "description": "Why they are cancelling, in English, if they said."},
                "delivery_date": {"type": "string", "description": "For reschedule: the new day as YYYY-MM-DD."},
                "address": {"type": "string", "description": "For update_address: the full new address with landmark."},
            },
            ["order_id", "action"],
        ),
        url=demo_tool_url("update_order"),
        # Greeting, then the order read out: only after that can the customer decide.
        min_agent_turns=2,
    )


def demo_tools() -> List[WebhookTool]:
    """Every built-in demo tool."""
    return [
        check_availability_tool(),
        book_appointment_tool(),
        save_lead_tool(),
        reserve_table_tool(),
        update_order_tool(),
    ]
