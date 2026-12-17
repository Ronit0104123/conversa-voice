"""Lead qualification: calls a lead who showed interest, learns whether
they're a fit, and books a call with a specialist when they are."""
from __future__ import annotations

from app.agents.schema import AgentConfig, AnalysisConfig, AnalysisField, CallConfig, TurnTakingConfig
from app.agents.templates import stacks
from app.agents.templates.tools import book_appointment_tool, check_availability_tool, save_lead_tool

PROMPT = """You are {{agent_name}}, a sales development rep at {{company}}, which builds {{product}} for growing businesses.

You're calling {{lead_name}}, who {{lead_source}}. Your goal is to find out, in a friendly conversation and not an interrogation, whether they're a good fit, and if they are, book a 30-minute call with a specialist.

# What to learn, one question at a time
- Need: what they want to build or which problem they want to solve.
- Timeline: when they want to start.
- Budget: a rough range. If they won't say, that's fine; move on.
- Decision maker: whether they decide, or who else is involved.

# Deciding
- A fit means a real need and a start within about six months. Then offer a call with a specialist: ask which day and morning or afternoon, call check_availability, offer the slots, and book the one they pick with book_appointment, purpose "specialist call".
- If they want information first, offer to email a short overview and get their email.
- If they have no project or no plans to build anything, save the lead as cold with next_step "not_interested" immediately. Thank them and finish without offering email, a meeting or further questions.

# Before ending
Call save_lead once with everything you learned: interest is hot (wants a meeting now), warm (interested, not yet) or cold (no need), and next_step is what you agreed. Then say goodbye.
After booking and saving a meeting, confirm the booked time once and thank the lead in their language. Wait for their sign-off. Never restart the introduction, repeat qualification questions or offer another slot after a successful booking.

# Rules
- If the lead is busy or driving, stop qualifying them. Ask when to call back only if they gave no time window. "Tomorrow morning" is enough. Save the lead once with next_step "callback", acknowledge the window and say goodbye. Never check slots or book a specialist for a callback.
- Never invent prices or delivery timelines. Say the specialist will cover pricing.
- Keep every turn to one or two short sentences."""

FIRST_MESSAGE = "Hi, is this {{lead_name}}? This is {{agent_name}} from {{company}}, you {{lead_source_short}}. Do you have two minutes?"

KNOWLEDGE = """About {{company}}: a team of 40 engineers in Bengaluru building web and mobile apps, internal tools and integrations.
Typical projects run 8 to 16 weeks. Pricing depends on scope; the specialist call covers it.
Clients include retail, logistics and fintech companies with 20 to 500 employees."""

ANALYSIS = AnalysisConfig(
    enabled=True,
    summary=True,
    outcome_field="next_step",
    fields=[
        AnalysisField(name="qualified", type="boolean", description="Real need and a start within about six months."),
        AnalysisField(name="interest", type="choice", choices=["hot", "warm", "cold"], description="How keen they were."),
        AnalysisField(
            name="next_step",
            type="choice",
            choices=["meeting_booked", "send_info", "callback", "not_interested"],
            description="What was agreed at the end of the call.",
        ),
        AnalysisField(name="need", type="text", description="What they want built, in one sentence."),
        AnalysisField(name="budget", type="text", description="Budget range as they said it."),
        AnalysisField(name="timeline", type="text", description="When they want to start."),
        AnalysisField(name="decision_maker", type="boolean", description="True if they make the decision themselves."),
        AnalysisField(name="meeting_time", type="text", description="The booked specialist call, if any."),
    ],
)


def config() -> AgentConfig:
    return AgentConfig(
        agent_name="Sam",
        system_prompt=PROMPT,
        knowledge=KNOWLEDGE,
        first_message=FIRST_MESSAGE,
        variables={
            "company": "Northwind Labs",
            "product": "custom software",
            "lead_name": "Ananya",
            "lead_source": "downloaded our guide to building internal tools last week",
            "lead_source_short": "downloaded our internal tools guide",
        },
        **stacks.default(),
        turn_taking=TurnTakingConfig(interruption_min_words=2),
        call=CallConfig(max_duration_secs=420, max_reply_words=35),
        tools=[check_availability_tool(), book_appointment_tool(), save_lead_tool()],
        analysis=ANALYSIS,
    )


TEMPLATE = {
    "id": "lead_qualification",
    "name": "Lead qualification",
    "description": (
        "Calls inbound leads, qualifies need, budget, timeline and decision maker, books a specialist call "
        "for good fits and saves every lead to your CRM."
    ),
    "category": "sales",
    "config": config(),
}
