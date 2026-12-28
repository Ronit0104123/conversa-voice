"""
Starter agents for the Studio's "New agent" picker, plus the public demo agent.

One module per template. Each exposes TEMPLATE: {id, name, description,
category, config}, where config is a complete AgentConfig on the free stack.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.agents.schema import AgentConfig
from app.agents.templates import (
    appointment_booking,
    benefits_verification,
    cod_confirmation,
    customer_support,
    demo,
    lead_qualification,
    restaurant,
    stacks,
)
from app.agents.templates.tools import (
    book_appointment_tool,
    check_availability_tool,
    demo_tool_url,
    demo_tools,
    public_api_url,
    reserve_table_tool,
    save_lead_tool,
    update_order_tool,
)

DEMO_AGENT_ID = demo.AGENT_ID
DEMO_AGENT_NAME = demo.NAME
DEMO_AGENT_DESCRIPTION = demo.DESCRIPTION
demo_agent_config = demo.config

BLANK = {
    "id": "blank",
    "name": "Blank agent",
    "description": "Start from scratch with the default stack and turn-taking settings.",
    "category": "general",
    "config": AgentConfig(**stacks.default()),
}

TEMPLATES: List[Dict[str, Any]] = [
    BLANK,
    cod_confirmation.TEMPLATE,
    lead_qualification.TEMPLATE,
    customer_support.TEMPLATE,
    appointment_booking.TEMPLATE,
    restaurant.TEMPLATE,
]

# Agents that eval suites run but the Studio's picker and the public site don't offer.
EVAL_ONLY: List[Dict[str, Any]] = [benefits_verification.TEMPLATE]

_BY_ID = {t["id"]: t for t in [*TEMPLATES, *EVAL_ONLY]}


def get_template(template_id: str) -> Optional[Dict[str, Any]]:
    """The template with a private copy of its config (safe to modify)."""
    template = _BY_ID.get(template_id)
    if template is None:
        return None
    return {**template, "config": template["config"].model_copy(deep=True)}


__all__ = [
    "DEMO_AGENT_DESCRIPTION",
    "DEMO_AGENT_ID",
    "DEMO_AGENT_NAME",
    "TEMPLATES",
    "book_appointment_tool",
    "check_availability_tool",
    "demo_agent_config",
    "demo_tool_url",
    "demo_tools",
    "get_template",
    "public_api_url",
    "reserve_table_tool",
    "save_lead_tool",
    "update_order_tool",
]
