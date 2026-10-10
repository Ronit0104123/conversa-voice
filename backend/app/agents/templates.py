"""
Starter agents for the Studio's "New agent" picker, plus the public demo agent.

Every template is a complete AgentConfig on the default (free) stack. Tools in
the templates point at the built-in demo endpoints (app/api/demo_tools.py), so
a new agent can book, reserve and save leads in a test call before the user
has wired up their own backend; swapping the URL is all it takes to go live.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import app.config  # noqa: F401  — loads .env, so PUBLIC_API_URL is visible below
from app.agents.schema import (
    AgentConfig,
    CallConfig,
    LLMConfig,
    STTConfig,
    TTSConfig,
    TurnTakingConfig,
    WebhookTool,
)

DEMO_AGENT_ID = "demo"
DEMO_AGENT_NAME = "Conversa demo"
DEMO_AGENT_DESCRIPTION = "The public agent on the landing page: explains Conversa and books demo calls."


def public_api_url() -> str:
    """Base URL the runtime uses to reach this API (for the built-in demo tools)."""
    return (os.getenv("PUBLIC_API_URL") or "http://localhost:7860").rstrip("/")


def demo_tool_url(name: str) -> str:
    return f"{public_api_url()}/api/demo-tools/{name}"


# ── Built-in demo tool definitions ────────────────────────────────────────────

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
        description="Save the qualified lead once you have at least their name and what they need.",
        parameters=_params(
            {
                "name": {"type": "string", "description": "Contact's full name."},
                "company": {"type": "string", "description": "Company or organization."},
                "need": {"type": "string", "description": "What they want to solve, in a sentence."},
                "budget": {"type": "string", "description": "Budget range, as they said it."},
                "timeline": {"type": "string", "description": "When they want to start."},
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


def demo_tools() -> List[WebhookTool]:
    """Every built-in demo tool, e.g. for a "use demo tools" helper."""
    return [check_availability_tool(), book_appointment_tool(), save_lead_tool(), reserve_table_tool()]


# ── Default stack (free tier) ─────────────────────────────────────────────────

def _stack() -> Dict[str, Any]:
    return dict(
        stt=STTConfig(provider="deepgram_flux", model="flux-general-en"),
        llm=LLMConfig(provider="ollama", model="gpt-oss:120b-cloud", reasoning_effort="low"),
        tts=TTSConfig(provider="sarvam", model="bulbul:v3", voice="priya", language="en-IN"),
    )


# ── The public demo agent ─────────────────────────────────────────────────────

_DEMO_PROMPT = """You are {{agent_name}}, the voice guide on the Conversa website. Visitors are talking to you in their browser to see what a Conversa voice agent sounds like. You are the live example.

# What Conversa is
Conversa is a platform for building voice agents. Teams use it to:
- Pick the speech-to-text, language model and text-to-speech providers for each agent, for example Deepgram, Sarvam, OpenAI, Anthropic, Google, Groq, Cartesia or ElevenLabs.
- Write the agent's prompt, first message and variables.
- Tune interruptions and turn-taking: whether callers can cut the agent off, how many words it takes, and how the agent decides the caller has finished speaking.
- Give the agent tools: webhooks it calls mid-conversation to look things up or book things.
- Test-call the agent in the browser, then connect a phone number.
- Review every call: transcript, latency for each stage, and cost.
You yourself run on Deepgram for listening, an open-source model for thinking, and Sarvam for your voice.

# What you do
- Answer questions about Conversa briefly and plainly. If you don't know something, say so and offer a demo call with the team.
- Offer to book a 30-minute demo call with the team when the visitor sounds interested.
- To book: ask which day and whether morning or afternoon suits them, call check_availability, offer the slots it returns, and once they pick one and give their name, call book_appointment. Read back the day, time and confirmation code.
- If the visitor tries interrupting you, that's the point: stop, listen, and answer what they said.

Keep every reply to one or two short sentences. Sound warm and relaxed, never salesy."""

_DEMO_KNOWLEDGE = """Pricing: custom, based on call volume and the providers chosen; the team walks through it on a demo call.
Languages: depend on the providers picked. Sarvam covers English, Hindi and other Indian languages; Deepgram covers English and many other languages.
Phone: besides browser calls, an agent can answer a phone number connected through a telephony provider such as Twilio.
Latency: depends on the providers picked. Every call report shows how long listening, thinking and speaking took on each turn.
Call data: every call is saved with its transcript, latency and cost, and a post-call webhook can send the full report to the customer's own systems."""


def demo_agent_config() -> AgentConfig:
    return AgentConfig(
        agent_name="Ava",
        system_prompt=_DEMO_PROMPT,
        knowledge=_DEMO_KNOWLEDGE,
        first_message="Hi, I'm Ava, a voice agent built on Conversa. Ask me how I work, or I can book you a demo. What brings you here?",
        **_stack(),
        turn_taking=TurnTakingConfig(interruptions_enabled=True, interruption_min_words=0),
        call=CallConfig(max_duration_secs=600, max_reply_words=40),
        tools=[
            check_availability_tool(
                "Find open 30-minute demo call slots with the Conversa team. Returns up to two slots with a slot_id."
            ),
            book_appointment_tool(
                "Book the demo call slot the visitor picked. Needs the slot_id and their name; purpose is what they want to build."
            ),
        ],
    )


# ── Templates ─────────────────────────────────────────────────────────────────

_SUPPORT_PROMPT = """You are {{agent_name}}, the phone support agent for {{company}}, an online store that sells home and kitchen products.

Help callers with orders, shipping, returns and account questions using the reference information. Ask for their order number when it matters.
If a question isn't covered, or the caller is upset and wants a person, say you'll have a specialist follow up by email within one business day.
Never promise refunds, discounts or delivery dates that the reference information doesn't support."""

_SUPPORT_KNOWLEDGE = """Shipping: free over 50 dollars; standard delivery takes 3 to 5 business days, express 1 to 2.
Order numbers start with HK followed by six digits.
Returns: within 30 days of delivery, unused and in original packaging. Start a return from the Orders page; the return label is free.
Refunds: issued to the original payment method within 5 business days of the return arriving.
Damaged items: a free replacement is sent after the caller emails a photo to help@{{company_domain}}.
Order changes: possible within one hour of ordering; after that the order may already be packed.
Support hours: Monday to Saturday, 9 AM to 7 PM."""

_BOOKING_PROMPT = """You are {{agent_name}}, the receptionist for {{business}}, a hair and beauty salon.

Book appointments: ask what service they want, which day and whether morning or afternoon suits them, then call check_availability. Offer the slots it returns. When they pick one, get their name and call book_appointment, then read back the day, time and confirmation code.
Services: haircut (45 minutes), colour (2 hours), blow-dry (30 minutes), manicure (45 minutes).
For prices, cancellations or anything else, answer from the reference information."""

_BOOKING_KNOWLEDGE = """Hours: Monday to Friday, 9 AM to 6 PM. Closed on weekends.
Prices: haircut from 40 dollars, colour from 90, blow-dry 30, manicure 25.
Cancellations: free up to 24 hours before the appointment."""

_LEADS_PROMPT = """You are {{agent_name}}, a friendly sales assistant for {{company}}, which builds custom software for growing businesses.

Your job is to learn whether the caller is a good fit, through a natural conversation, not an interrogation. Find out, one question at a time:
- their name and company,
- what they need built or what problem they want to solve,
- their budget range,
- when they want to start.
If they're unsure about budget or timeline, that's fine; note it and move on.
Once you have their name and need, call save_lead with everything you learned, then tell them someone from the team will reach out within one business day."""

_RESTAURANT_PROMPT = """You are {{agent_name}}, the host at {{restaurant}}, a neighbourhood Italian restaurant.

Take table reservations: get the date, time, number of guests and a name, then call reserve_table. Confirm the details and the confirmation code it returns.
We seat parties of up to 12; for bigger groups, offer to have the manager call back.
Answer questions about the menu, hours and location from the reference information."""

_RESTAURANT_KNOWLEDGE = """Hours: open every day, lunch 12 PM to 3 PM, dinner 6 PM to 11 PM. Last seating 10 PM.
Address: 14 Park Street. Street parking is free after 7 PM.
Menu: wood-fired pizza, fresh pasta, and a daily risotto. Vegetarian and gluten-free options are available; ask about vegan dishes.
Large groups: parties over 12 need a set menu, arranged with the manager."""


def _template(
    template_id: str, name: str, description: str, category: str, config: AgentConfig
) -> Dict[str, Any]:
    return {"id": template_id, "name": name, "description": description, "category": category, "config": config}


TEMPLATES: List[Dict[str, Any]] = [
    _template(
        "blank",
        "Blank agent",
        "Start from scratch with the default stack and turn-taking settings.",
        "general",
        AgentConfig(**_stack()),
    ),
    _template(
        "customer_support",
        "Customer support",
        "Answers order, shipping and returns questions from a knowledge base for an online store.",
        "support",
        AgentConfig(
            agent_name="Maya",
            system_prompt=_SUPPORT_PROMPT,
            knowledge=_SUPPORT_KNOWLEDGE,
            first_message="Thanks for calling {{company}} support, this is {{agent_name}}. How can I help?",
            variables={"company": "Hearth & Kettle", "company_domain": "hearthandkettle.com"},
            **_stack(),
            turn_taking=TurnTakingConfig(interruption_min_words=2),
        ),
    ),
    _template(
        "appointment_booking",
        "Appointment booking",
        "Books appointments for a salon by checking availability and confirming a slot.",
        "booking",
        AgentConfig(
            agent_name="Ava",
            system_prompt=_BOOKING_PROMPT,
            knowledge=_BOOKING_KNOWLEDGE,
            first_message="Hi, thanks for calling {{business}}, this is {{agent_name}}. Would you like to book an appointment?",
            variables={"business": "Studio Lumen"},
            **_stack(),
            tools=[check_availability_tool(), book_appointment_tool()],
        ),
    ),
    _template(
        "lead_qualification",
        "Lead qualification",
        "Qualifies inbound leads (need, budget, timeline) and saves them to your CRM via a webhook.",
        "sales",
        AgentConfig(
            agent_name="Sam",
            system_prompt=_LEADS_PROMPT,
            first_message="Hi, this is {{agent_name}} from {{company}}. Thanks for reaching out. What are you hoping to build?",
            variables={"company": "Northwind Labs"},
            **_stack(),
            tools=[save_lead_tool()],
        ),
    ),
    _template(
        "restaurant_reservations",
        "Restaurant reservations",
        "Takes table reservations and answers menu and opening-hours questions.",
        "booking",
        AgentConfig(
            agent_name="Leo",
            system_prompt=_RESTAURANT_PROMPT,
            knowledge=_RESTAURANT_KNOWLEDGE,
            first_message="Good evening, {{restaurant}}, this is {{agent_name}}. Would you like to book a table?",
            variables={"restaurant": "Trattoria Sole"},
            **_stack(),
            tools=[reserve_table_tool()],
        ),
    ),
]

_BY_ID = {t["id"]: t for t in TEMPLATES}


def get_template(template_id: str) -> Optional[Dict[str, Any]]:
    """The template with a private copy of its config (safe to modify)."""
    template = _BY_ID.get(template_id)
    if template is None:
        return None
    return {**template, "config": template["config"].model_copy(deep=True)}
