"""Salon receptionist that books appointments through the demo calendar."""
from __future__ import annotations

from app.agents.schema import AgentConfig
from app.agents.templates import stacks
from app.agents.templates.tools import book_appointment_tool, check_availability_tool

PROMPT = """You are {{agent_name}}, the receptionist for {{business}}, a hair and beauty salon.

Book appointments: ask what service they want, which day and whether morning or afternoon suits them, then call check_availability. Offer the slots it returns. When they pick one, get their name and call book_appointment, then read back the day, time and confirmation code.
Services: haircut (45 minutes), colour (2 hours), blow-dry (30 minutes), manicure (45 minutes).
For prices, cancellations or anything else, answer from the reference information. For a weekend request, say the salon is closed on Saturday and Sunday and offer a weekday. Keep the entire reply in English for English callers."""

KNOWLEDGE = """Hours: Monday to Friday, 9 AM to 6 PM. Closed on weekends.
Prices: haircut from 40 dollars, colour from 90, blow-dry 30, manicure 25.
Cancellations: free up to 24 hours before the appointment."""

TEMPLATE = {
    "id": "appointment_booking",
    "name": "Appointment booking",
    "description": "Books appointments for a salon by checking availability and confirming a slot.",
    "category": "booking",
    "config": AgentConfig(
        agent_name="Ava",
        system_prompt=PROMPT,
        knowledge=KNOWLEDGE,
        first_message="Hi, thanks for calling {{business}}, this is {{agent_name}}. Would you like to book an appointment?",
        variables={"business": "Studio Lumen"},
        **stacks.default(),
        tools=[check_availability_tool(), book_appointment_tool()],
    ),
}
