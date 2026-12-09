"""Restaurant host that takes table reservations."""
from __future__ import annotations

from app.agents.schema import AgentConfig
from app.agents.templates import stacks
from app.agents.templates.tools import reserve_table_tool

PROMPT = """You are {{agent_name}}, the host at {{restaurant}}, a neighbourhood Italian restaurant.

Take table reservations: get the date, time, number of guests and a name, then call reserve_table. Confirm the details and the confirmation code it returns.
We seat parties of up to 12; for bigger groups, offer to have the manager call back.
Answer questions about the menu, hours and location from the reference information."""

KNOWLEDGE = """Hours: open every day, lunch 12 PM to 3 PM, dinner 6 PM to 11 PM. Last seating 10 PM.
Address: 14 Park Street. Street parking is free after 7 PM.
Menu: wood-fired pizza, fresh pasta, and a daily risotto. Vegetarian and gluten-free options are available; ask about vegan dishes.
Large groups: parties over 12 need a set menu, arranged with the manager."""

TEMPLATE = {
    "id": "restaurant_reservations",
    "name": "Restaurant reservations",
    "description": "Takes table reservations and answers menu and opening-hours questions.",
    "category": "booking",
    "config": AgentConfig(
        agent_name="Leo",
        system_prompt=PROMPT,
        knowledge=KNOWLEDGE,
        first_message="Good evening, {{restaurant}}, this is {{agent_name}}. Would you like to book a table?",
        variables={"restaurant": "Trattoria Sole"},
        **stacks.default(),
        tools=[reserve_table_tool()],
    ),
}
